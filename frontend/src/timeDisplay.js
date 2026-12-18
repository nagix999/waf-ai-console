// SQLite timestamps without an offset are UTC. Wall times entered in the console are Korean.
export const KST_ZONE = "Asia/Seoul";
const zoned = /(?:Z|[+-]\d{2}:?\d{2})$/i;

export function dateValue(value) {
  if (!value) return null;
  const date = new Date(typeof value === "string" && !zoned.test(value) ? `${value}Z` : value);
  return Number.isNaN(date.getTime()) ? null : date;
}

export function filterInstant(value) {
  return new Date(zoned.test(value) ? value : `${value}+09:00`);
}

export function kstInput(value) {
  const date = dateValue(value);
  return date ? new Date(date.getTime() + 9 * 3600000).toISOString().slice(0, 23) : "";
}

const kstClock = new Intl.DateTimeFormat("en-GB", {
  timeZone: KST_ZONE, hourCycle: "h23", year: "numeric", month: "2-digit", day: "2-digit",
  hour: "2-digit", minute: "2-digit", second: "2-digit",
});

export function kstTimestamp(date, showSeconds) {
  const parts = Object.fromEntries(kstClock.formatToParts(date).map(part => [part.type, part.value]));
  const minute = `${parts.year}-${parts.month}-${parts.day} ${parts.hour}:${parts.minute}`;
  return showSeconds ? `${minute}:${parts.second} KST` : minute;
}

export function formatKst(value, fallback = "—") {
  const date = dateValue(value);
  return date ? kstTimestamp(date, true) : fallback;
}
