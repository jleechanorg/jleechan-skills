from pathlib import Path
import sys
p = Path(sys.argv[1]); s = p.read_text()
for a,b in [
    ('    @State private var threadUnsupported = false\n', ''),
    ('selectedLaneID == "instinct" && !threadUnsupported', 'selectedLaneID == "instinct"'),
    ('|\\(threadUnsupported)|', '|'),
    ('''            } catch InstinctClientError.threadUnsupported {
                if !Task.isCancelled { threadUnsupported = true }
                return
''', ''),
    ('            threadUnsupported = false\n', ''),
]:
    assert s.count(a) == 1, a
    s = s.replace(a,b)
p.write_text(s)
