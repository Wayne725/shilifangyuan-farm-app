const commonProviders = ["gmail.com", "yahoo.com.tw", "yahoo.com", "hotmail.com", "outlook.com", "icloud.com", "msn.com", "live.com", "qq.com"];
const knownDomains = new Set([...commonProviders, "hotmail.com.tw", "ymail.com", "me.com", "mac.com", "mail.com", "gmx.com", "163.com", "126.com", "hinet.net"]);
const domainFixes: Record<string, string> = { "gmail.com.tw": "gmail.com", "gmail.co.tw": "gmail.com" };
const suffixFixes: [string, string][] = [
  ["con.tw", "com.tw"], ["cpm.tw", "com.tw"], ["comtw", "com.tw"],
  ...["con", "cpm", "cmo", "ocm", "comm", "coom", "vom", "xom", "cim", "comn"].map((typo): [string, string] => [typo, "com"]),
];

function editDistance(a: string, b: string): number {
  const rows = Array.from({ length: a.length + 1 }, (_, i) => [i, ...Array<number>(b.length).fill(0)]);
  for (let j = 1; j <= b.length; j += 1) rows[0][j] = j;
  for (let i = 1; i <= a.length; i += 1) {
    for (let j = 1; j <= b.length; j += 1) {
      const cost = a[i - 1] === b[j - 1] ? 0 : 1;
      rows[i][j] = Math.min(rows[i - 1][j] + 1, rows[i][j - 1] + 1, rows[i - 1][j - 1] + cost);
      if (i > 1 && j > 1 && a[i - 1] === b[j - 2] && a[i - 2] === b[j - 1]) rows[i][j] = Math.min(rows[i][j], rows[i - 2][j - 2] + 1);
    }
  }
  return rows[a.length][b.length];
}

function fixSuffix(domain: string): string {
  const match = suffixFixes.find(([typo]) => domain.endsWith(`.${typo}`));
  return match ? `${domain.slice(0, -match[0].length)}${match[1]}` : domain;
}

function nearestProvider(domain: string): string {
  if (knownDomains.has(domain) || domain.length < 5) return domain;
  const limit = domain.length >= 8 ? 2 : 1;
  const [best] = commonProviders
    .map(provider => ({ provider, distance: editDistance(domain, provider) }))
    .filter(candidate => candidate.distance <= limit)
    .sort((left, right) => left.distance - right.distance);
  return best?.provider ?? domain;
}

export function suggestEmailFix(value: string): string | null {
  const email = value.trim();
  const at = email.lastIndexOf("@");
  if (at < 1 || at === email.length - 1) return null;
  const domain = email.slice(at + 1).toLowerCase();
  if (knownDomains.has(domain)) return null;
  const fixed = nearestProvider(domainFixes[domain] ?? fixSuffix(domain));
  return fixed === domain ? null : `${email.slice(0, at)}@${fixed}`;
}
