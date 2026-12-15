from pathlib import Path
import sys
r = Path(sys.argv[1]); p = r/'Sources/Mairon/LaneThreads.swift'; s = p.read_text()
a = 'try await Task.sleep(for: .seconds(3))\n                    throw InstinctClientError.threadUnsupported'
b = 'try await Task.sleep(for: .seconds(12))\n                    throw InstinctClientError.threadUnsupported'
c = 'return UIFixtureThread.serve(request, includeLinks: true, includeUncertain: false)'
d = '''return ThreadPage(items: [ThreadItem(guid: "fx-history-latest", ts: 1_800_000_000_000,
                                                     text: "Latest synced fixture reply")],
                                  nextAfter: "v3:20:0000000000000000", epoch: "downgrade-fixture")'''
assert s.count(a) == s.count(c) == 1
p.write_text(s.replace(a,b).replace(c,d))
p = r/'UITests/ConversationUITests.swift'; s = p.read_text(); start = s.index('    func testRelayDowngradeKeepsLatestSyncedConversation'); end = s.index('    func testInstinctThreadShowsMessagesSentOutsideMaironAndPagesEarlier', start)
seq = s[start:end].replace('Sent from another device','Latest synced fixture reply').replace('timeout: 5)', 'timeout: 16)')
p.write_text(s[:start]+seq+s[end:])
