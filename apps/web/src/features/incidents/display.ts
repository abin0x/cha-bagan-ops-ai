import { formatClock, formatDateTime, rate as formatRate } from '@/lib/format';
import type { SourceMode } from '@/lib/models';

const dateTime = new Intl.DateTimeFormat('en-GB', {
  timeZone: 'Asia/Dhaka',
  day: '2-digit',
  month: 'short',
  hour: '2-digit',
  minute: '2-digit',
  hourCycle: 'h23',
});

const dateTimeWithSeconds = new Intl.DateTimeFormat('en-GB', {
  timeZone: 'Asia/Dhaka',
  day: '2-digit',
  month: 'short',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hourCycle: 'h23',
});

export function time(value?: string | null, full = false) {
  if (!value) return 'Unknown';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return 'Unknown';
  return full ? `${dateTimeWithSeconds.format(date)} BDT` : formatDateTime(value);
}

export function interval(start?: string | null, end?: string | null) {
  if (!start || !end) return 'Unknown time window';
  const first = new Date(start);
  const last = new Date(end);
  if (Number.isNaN(first.getTime()) || Number.isNaN(last.getTime())) return 'Unknown time window';
  return `${dateTime.format(first)}–${formatClock(end)} BDT`;
}

export function count(value?: number | null, precision = 2) {
  return value == null ? 'Unknown' : value.toLocaleString('en-GB', { maximumFractionDigits: precision });
}

export function rate(failed?: number | null, total?: number | null) {
  return failed == null || total == null ? 'Unknown' : formatRate(failed, total);
}

export function humanize(value: string) {
  const spaced = value.replace(/[_-]/g, ' ').toLowerCase();
  return spaced.charAt(0).toUpperCase() + spaced.slice(1);
}

export function sourceLabel(value: SourceMode) {
  return value.charAt(0).toUpperCase() + value.slice(1);
}

export function withQuery(href: string, key: string, value?: string) {
  const [path, query] = href.split('?');
  const search = new URLSearchParams(query);
  if (value) search.set(key, value);
  else search.delete(key);
  return search.size ? `${path}?${search}` : path;
}
