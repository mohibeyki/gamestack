import Foundation
import Testing
@testable import Gamestack

struct UnlockIdentityTests {
    private func unlock(_ extra: String) throws -> Unlock {
        let json = #"{"igdb_id":1,"game_name":"G","store":"psn","id":"5","name":"N"\#(extra)}"#
        return try APIClient.decode(Unlock.self, from: Data(json.utf8))
    }

    @Test func identityUsesGameKeyWhenPresent() throws {
        let a = try unlock(#","game_key":"NPWR1_00""#)
        let b = try unlock(#","game_key":"NPWR2_00""#)
        #expect(a.id != b.id)
        #expect(try unlock("").gameKey == nil)
    }

    @Test func hiddenLockedWithoutIcons() throws {
        let json = #"{"id":"x","name":"Hidden achievement","description":null,"icon_url":null,"icon_locked_url":null,"hidden":true,"earned":false,"earned_at":null,"rarity":null,"trophy_type":null,"group":null}"#
        let a = try APIClient.decode(Achievement.self, from: Data(json.utf8))
        #expect(a.iconUrl == nil && a.iconLockedUrl == nil)
    }
}
