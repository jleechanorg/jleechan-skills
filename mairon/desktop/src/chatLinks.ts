export type ChatLinkPart = { text: string; href?: string };

export function chatLinkParts(text: string): ChatLinkPart[] {
  const parts: ChatLinkPart[] = [];
  let end = 0;
  for (const match of text.matchAll(/(?<![\p{L}\p{N}_:/@.=%+\-])https:\/\/[^\s\u0000-\u001f\u007f<>"“”‘’`]+/giu)) {
    let label = match[0];
    let previous: string;
    do {
      previous = label;
      label = label.replace(/[.,;:!?']+$/u, "");
      for (const [open, close] of [["(", ")"], ["[", "]"], ["{", "}"]]) {
        if (label.endsWith(close) && label.split(close).length > label.split(open).length) {
          label = label.slice(0, -1);
        }
      }
    } while (label !== previous);
    const authority = label.slice(8).split(/[/?#]/, 1)[0];
    if (!authority || label.includes("\\") || authority.includes("@")) continue;
    try {
      const url = new URL(label);
      if (url.protocol !== "https:" || !url.hostname || url.username || url.password) continue;
      if (end < match.index) parts.push({ text: text.slice(end, match.index) });
      parts.push({ text: label, href: url.href });
      end = match.index + label.length;
    } catch {
      // Invalid destinations stay as ordinary message text.
    }
  }
  if (end < text.length) parts.push({ text: text.slice(end) });
  return parts;
}
