import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import igdb, import_csv
from app.board import seed_profile_board
from app.database import Base
from app.models import BoardCard, BoardColumn, IGDBGame, Profile

CSV = (
    "igdb_id,steam_app_id,title,genres,platform\n"
    '1,,"Alpha, The Game",Action|RPG,Steam\n'
    "2,,Beta,Puzzle,Steam\n"
    ",,No Id,Puzzle,Steam\n"
    "3,,Gamma,Puzzle,Steam\n"
    "9,,Missing,Puzzle,Steam\n"
)


@pytest.fixture
def session_factory():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    yield sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    Base.metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture
def setup(session_factory, monkeypatch, tmp_path):
    with session_factory() as db:
        profile = Profile(name="Me", name_key="me")
        db.add(profile)
        db.flush()
        seed_profile_board(db, profile.id)
        db.add(IGDBGame(igdb_id=3, name="Gamma", slug="gamma", raw_data={}))
        db.commit()
    calls = []

    def fake_records(db, profile_id, ids):
        calls.extend(ids)
        return [{"id": i, "name": f"Game {i}", "slug": f"game-{i}", "game_type": 0} for i in ids if i != 9]

    monkeypatch.setattr(igdb, "get_games_by_ids", fake_records)
    path = tmp_path / "games.csv"
    path.write_text(CSV)
    return session_factory, path, calls


def run(factory, path, **kwargs):
    with factory() as db:
        profile = import_csv.find_profile(db, "me")
        column = import_csv.find_status(db, profile, kwargs.pop("status", "backlog-ish"))
        return import_csv.import_rows(db, profile, column, import_csv.read_rows(path), **kwargs)


def test_import_adds_skips_and_is_idempotent(setup):
    factory, path, calls = setup
    with factory() as db:
        db.add(BoardColumn(profile_id=1, name="Backlog-ish", position=99999))
        db.commit()
    first = run(factory, path)
    assert [a.split(" (")[-1] for a in first.added] == ["1)", "2)", "3)"]
    assert first.skipped == ["No Id: no IGDB id"]
    assert len(first.failed) == 1 and "9" in first.failed[0]
    with factory() as db:
        cards = db.scalars(select(BoardCard)).all()
        assert len(cards) == 3
        assert {c.column.name for c in cards} == {"Backlog-ish"}
    second = run(factory, path)
    assert second.added == [] and len(second.existing) == 3 and len(second.failed) == 1


def test_existing_card_is_not_moved_and_dry_run_writes_nothing(setup):
    factory, path, calls = setup
    with factory() as db:
        owned = db.scalar(select(BoardColumn).where(BoardColumn.name == "Owned"))
        db.add(IGDBGame(igdb_id=2, name="Beta", slug="beta", raw_data={}))
        db.flush()
        db.add(BoardCard(profile_id=1, igdb_id=2, column_id=owned.id, position=1024))
        db.commit()
    dry = run(factory, path, status="WISHLIST", dry_run=True)
    assert len(dry.added) == 3 and len(dry.existing) == 1 and calls == []
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(BoardCard)) == 1
    run(factory, path, status="wishlist")
    with factory() as db:
        assert db.scalar(select(BoardCard.column_id).where(BoardCard.igdb_id == 2)) == owned.id


def test_unknown_profile_and_status_list_options(setup, capsys):
    factory, path, _ = setup
    with factory() as db:
        with pytest.raises(import_csv.CSVImportError, match="Profiles: Me"):
            import_csv.find_profile(db, "nobody")
        with pytest.raises(import_csv.CSVImportError, match="Statuses: Wishlist, Owned"):
            import_csv.find_status(db, db.get(Profile, 1), "Nope")


def test_csv_without_igdb_id_column(tmp_path):
    bad = tmp_path / "bad.csv"
    bad.write_text("title\nX\n")
    with pytest.raises(import_csv.CSVImportError, match="igdb_id"):
        import_csv.read_rows(bad)


def test_per_row_status_column_when_no_status_given(setup, tmp_path):
    factory, _, _ = setup
    path = tmp_path / "export.csv"
    path.write_text("igdb_id,title,status\n1,Alpha,owned\n2,Beta,Playlist\n,No Id,Nowhere\n")
    with factory() as db:
        profile = import_csv.find_profile(db, "me")
        summary = import_csv.import_rows(db, profile, None, import_csv.read_rows(path))
    assert len(summary.added) == 2 and summary.skipped == ["No Id: no IGDB id"]
    with factory() as db:
        placed = {c.igdb_id: c.column.name for c in db.scalars(select(BoardCard))}
    assert placed == {1: "Owned", 2: "Playlist"}


def test_unknown_or_missing_status_is_an_error_before_anything_is_added(setup, tmp_path, capsys):
    factory, _, calls = setup
    bad = tmp_path / "bad.csv"
    bad.write_text("igdb_id,title,status\n1,Alpha,Owned\n2,Beta,Nope\n3,Gamma,\n")
    with factory() as db:
        profile = import_csv.find_profile(db, "me")
        with pytest.raises(import_csv.CSVImportError, match="'Nope', \\(empty\\)"):
            import_csv.import_rows(db, profile, None, import_csv.read_rows(bad))
        assert db.scalar(select(func.count()).select_from(BoardCard)) == 0
    assert calls == []
    plain = tmp_path / "plain.csv"
    plain.write_text("igdb_id,title\n1,Alpha\n")
    with factory() as db:
        with pytest.raises(import_csv.CSVImportError, match="no status column"):
            import_csv.import_rows(db, db.get(Profile, 1), None, import_csv.read_rows(plain))


def test_formula_guarded_status_names_still_match(setup, tmp_path):
    factory, _, _ = setup
    with factory() as db:
        db.add(BoardColumn(profile_id=1, name="=Odd", position=90000))
        db.add(BoardColumn(profile_id=1, name="'Quoted", position=90001))
        db.commit()
    path = tmp_path / "export.csv"
    path.write_text("igdb_id,title,status\n1,Alpha,'=Odd\n2,Beta,'Quoted\n")
    with factory() as db:
        profile = import_csv.find_profile(db, "me")
        summary = import_csv.import_rows(db, profile, None, import_csv.read_rows(path))
        assert summary.failed == [] and len(summary.added) == 2
        placed = {c.igdb_id: c.column.name for c in db.scalars(select(BoardCard))}
    assert placed == {1: "=Odd", 2: "'Quoted"}  # only a quote before a formula character is undone


def test_a_failed_row_does_not_hide_a_later_duplicate(setup, tmp_path, monkeypatch):
    factory, _, _ = setup
    attempts = []

    def flaky(db, profile_id, igdb_id):
        attempts.append(igdb_id)
        if len(attempts) == 1:
            raise igdb.IGDBError("IGDB is down")
        return IGDBGame(igdb_id=igdb_id, name="Alpha", raw_data={})

    monkeypatch.setattr(import_csv, "add_game_by_id", flaky)
    path = tmp_path / "dup.csv"
    path.write_text("igdb_id,title,status\n1,Alpha,Owned\n1,Alpha again,Owned\n")
    with factory() as db:
        profile = import_csv.find_profile(db, "me")
        summary = import_csv.import_rows(db, profile, None, import_csv.read_rows(path))
    assert attempts == [1, 1] and len(summary.failed) == 1 and len(summary.added) == 1 and summary.existing == []


def test_unmigrated_database_says_to_run_migrations(tmp_path, monkeypatch, capsys):
    from sqlalchemy.exc import OperationalError

    def broken(*_):
        raise OperationalError("SELECT", {}, Exception("no such table: profiles"))

    path = tmp_path / "games.csv"
    path.write_text("igdb_id,title,status\n1,Alpha,Owned\n")
    monkeypatch.setattr(import_csv, "find_profile", broken)
    assert import_csv.main([str(path), "--profile", "me"]) == 2
    err = capsys.readouterr().err
    assert "Run migrations first" in err and "Traceback" not in err
