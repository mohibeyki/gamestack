from importlib.metadata import version

VERSION = version("gamestack-cli")


class CliError(Exception):
    pass
