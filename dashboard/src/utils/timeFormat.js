/**
 * Format duration in seconds to consistent `mm:ss` (zero-padded).
 */
export function formatDurationMmSs(totalSeconds) {
  const num = Number(totalSeconds);
  const safe = Number.isFinite(num) && num > 0 ? Math.floor(num) : 0;
  const mins = Math.floor(safe / 60);
  const secs = safe % 60;
  return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
}

/**
 * Format scan interval seconds to human-readable label (e.g. `10-Minute / 600s` or `01:30 / 90s`).
 */
export function formatIntervalLabel(intervalSeconds) {
  const num = Number(intervalSeconds);
  const safe = Number.isFinite(num) && num > 0 ? Math.floor(num) : 300;
  if (safe % 60 === 0) {
    return `${safe / 60}-Minute / ${safe}s`;
  }
  return `${formatDurationMmSs(safe)} / ${safe}s`;
}
