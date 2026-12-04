const localClock = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Asia/Dhaka",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});

const localDateTime = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Asia/Dhaka",
  day: "2-digit",
  month: "short",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});

export const numberFormat = new Intl.NumberFormat("en-US");

export function formatClock(value: string | null | undefined) {
  if (!value) return "Unknown";
  return localClock.format(new Date(value));
}

export function formatDateTime(value: string | null | undefined) {
  if (!value) return "Unknown";
  return `${localDateTime.format(new Date(value))} BDT`;
}

export function rate(failures: number, total: number, maximumFractionDigits = 4) {
  if (total === 0) return "Unknown";
  return new Intl.NumberFormat("en-US", { style: "percent", maximumFractionDigits }).format(failures / total);
}
