/**
 * Lightweight list virtualization utilities for Container Logs Viewer.
 * Supports variable/measured row heights and overscan for smooth scrolling.
 */

export const DEFAULT_ROW_HEIGHT = 30;

/**
 * Pure calculation of visible item range for a scrollable viewport.
 * Uses binary search over cumulative row offsets.
 */
export function calculateVisibleRange({
  scrollTop = 0,
  viewportHeight = 600,
  itemCount = 0,
  getItemHeight = () => DEFAULT_ROW_HEIGHT,
  overscan = 10,
}) {
  if (itemCount <= 0) {
    return {
      startIndex: 0,
      endIndex: -1,
      totalHeight: 0,
      offsetTop: 0,
      offsetBottom: 0,
    };
  }

  const offsets = new Array(itemCount + 1);
  offsets[0] = 0;
  for (let i = 0; i < itemCount; i++) {
    const h = Number(getItemHeight(i));
    offsets[i + 1] = offsets[i] + (Number.isFinite(h) && h > 0 ? h : DEFAULT_ROW_HEIGHT);
  }

  const totalHeight = offsets[itemCount];
  const clampedScrollTop = Math.max(0, Math.min(scrollTop, totalHeight));
  const viewportBottom = clampedScrollTop + Math.max(0, viewportHeight);

  // Binary search for first index whose bottom > clampedScrollTop
  let lo = 0;
  let hi = itemCount - 1;
  while (lo < hi) {
    const mid = (lo + hi) >>> 1;
    if (offsets[mid + 1] <= clampedScrollTop) {
      lo = mid + 1;
    } else {
      hi = mid;
    }
  }
  const rawStart = lo;

  // Binary search for last index whose top < viewportBottom
  lo = rawStart;
  hi = itemCount - 1;
  while (lo < hi) {
    const mid = (lo + hi + 1) >>> 1;
    if (offsets[mid] < viewportBottom) {
      lo = mid;
    } else {
      hi = mid - 1;
    }
  }
  const rawEnd = lo;

  const startIndex = Math.max(0, rawStart - overscan);
  const endIndex = Math.min(itemCount - 1, rawEnd + overscan);
  const offsetTop = offsets[startIndex];
  const offsetBottom = Math.max(0, totalHeight - offsets[endIndex + 1]);

  return {
    startIndex,
    endIndex,
    totalHeight,
    offsetTop,
    offsetBottom,
  };
}
