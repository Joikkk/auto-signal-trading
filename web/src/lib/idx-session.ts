export type IdxSessionStatus =
  | "Pre-Open"
  | "Open"
  | "Break"
  | "Pre-Close"
  | "Closed"
  | "Libur";

/**
 * Computes regular BEI (IDX) session status in Asia/Jakarta (WIB).
 * Follows PRD v1.1 Section 4.3 schedule.
 */
export function getIdxSessionStatus(
  now: Date = new Date(),
  holidayDates?: Set<string>
): IdxSessionStatus {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Jakarta",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    weekday: "short",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).formatToParts(now);

  const get = (type: string) =>
    parts.find((p) => p.type === type)?.value ?? "";
  const dateStr = `${get("year")}-${get("month")}-${get("day")}`;
  const weekday = get("weekday");
  if (weekday === "Sat" || weekday === "Sun") return "Closed";
  if (holidayDates?.has(dateStr)) return "Libur";

  const minutes = Number(get("hour")) * 60 + Number(get("minute"));
  const isFri = weekday === "Fri";

  if (minutes >= 8 * 60 + 45 && minutes < 9 * 60) return "Pre-Open";
  if (isFri) {
    if (minutes >= 9 * 60 && minutes < 11 * 60 + 30) return "Open";
    if (minutes >= 11 * 60 + 30 && minutes < 14 * 60) return "Break";
    if (minutes >= 14 * 60 && minutes < 15 * 60 + 50) return "Open";
  } else {
    if (minutes >= 9 * 60 && minutes < 12 * 60) return "Open";
    if (minutes >= 12 * 60 && minutes < 13 * 60 + 30) return "Break";
    if (minutes >= 13 * 60 + 30 && minutes < 15 * 60 + 50) return "Open";
  }
  if (minutes >= 15 * 60 + 50 && minutes <= 16 * 60) return "Pre-Close";
  return "Closed";
}
