// Pure routing and parsing for the browser quota probe.
export function safeQuotaURL(raw) {
  if (typeof raw !== 'string') return null;
  try {
    const url = new URL(raw);
    if (url.origin !== 'https://chatgpt.com' || url.username || url.password || url.hash) return null;
    if (!/(^|\/)(usage|quota|limits)(\/|$)/i.test(url.pathname)) return null;
    return url.href;
  } catch { return null; }
}

export function remainingPercent(text) {
  if (typeof text !== 'string') return null;
  const matches = [...text.matchAll(/(?<![\d.\-])([0-9]{1,3}(?:\.[0-9]+)?)\s*%\s*(?:remaining|left|available)\b/gi)];
  if (matches.length !== 1) return null;
  const number = Number(matches[0][1]);
  return Number.isFinite(number) && number >= 0 && number <= 100 ? number : null;
}
