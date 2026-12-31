import { getSessionMeta } from './klineSessions.js';

function drawRoundedRect(ctx, x, y, w, h, r) {
  const radius = Math.min(r, w / 2, h / 2);
  ctx.beginPath();
  ctx.moveTo(x + radius, y);
  ctx.lineTo(x + w - radius, y);
  ctx.quadraticCurveTo(x + w, y, x + w, y + radius);
  ctx.lineTo(x + w, y + h - radius);
  ctx.quadraticCurveTo(x + w, y + h, x + w - radius, y + h);
  ctx.lineTo(x + radius, y + h);
  ctx.quadraticCurveTo(x, y + h, x, y + h - radius);
  ctx.lineTo(x, y + radius);
  ctx.quadraticCurveTo(x, y, x + radius, y);
  ctx.closePath();
}

/**
 * Draw crisp vector Moomoo-style session symbol centered at (cx, cy).
 * Uses Canvas 2D geometry (no OS-dependent emoji fonts).
 */
function drawSessionIcon(ctx, session, cx, cy, color) {
  ctx.save();
  ctx.strokeStyle = color;
  ctx.fillStyle = color;
  ctx.lineWidth = 1.3;
  ctx.lineCap = 'round';
  ctx.lineJoin = 'round';

  if (session === 'PRE') {
    // Sunrise: horizon line + half sun + 3 rays
    const hy = cy + 2.6;
    ctx.beginPath();
    ctx.moveTo(cx - 5.2, hy);
    ctx.lineTo(cx + 5.2, hy);
    ctx.stroke();

    ctx.beginPath();
    ctx.arc(cx, hy, 2.8, Math.PI, 0, false);
    ctx.closePath();
    ctx.fill();

    const angles = [-Math.PI * 0.78, -Math.PI * 0.5, -Math.PI * 0.22];
    for (const a of angles) {
      ctx.beginPath();
      ctx.moveTo(cx + Math.cos(a) * 4.1, hy + Math.sin(a) * 4.1);
      ctx.lineTo(cx + Math.cos(a) * 5.6, hy + Math.sin(a) * 5.6);
      ctx.stroke();
    }
  } else if (session === 'RTH') {
    // Full Sun: center disc + 8 rays
    ctx.beginPath();
    ctx.arc(cx, cy, 2.6, 0, Math.PI * 2);
    ctx.fill();

    for (let i = 0; i < 8; i += 1) {
      const a = (i * Math.PI) / 4;
      ctx.beginPath();
      ctx.moveTo(cx + Math.cos(a) * 4.0, cy + Math.sin(a) * 4.0);
      ctx.lineTo(cx + Math.cos(a) * 5.5, cy + Math.sin(a) * 5.5);
      ctx.stroke();
    }
  } else if (session === 'POST' || session === 'OVN') {
    // Crescent Moon (two arcs clipped via winding)
    ctx.beginPath();
    ctx.arc(cx, cy, 4.4, 0.35 * Math.PI, 1.65 * Math.PI, false);
    ctx.arc(cx + 2.2, cy - 0.6, 3.6, 1.55 * Math.PI, 0.45 * Math.PI, true);
    ctx.closePath();
    ctx.fill();

    if (session === 'OVN') {
      // Tiny star dot beside the moon for overnight
      const sx = cx + 4.3;
      const sy = cy - 2.6;
      ctx.beginPath();
      ctx.arc(sx, sy, 1.1, 0, Math.PI * 2);
      ctx.fill();
    }
  }

  ctx.restore();
}

/**
 * Lightweight Charts v5 ISeriesPrimitive that renders Moomoo-style intraday
 * trading session bands, dashed vertical boundary lines, and crisp vector
 * Sunrise / Sun / Crescent Moon pill badges anchored to chart coordinates.
 */
export class KlineSessionPrimitive {
  constructor(segments = [], isDark = false) {
    this._segments = Array.isArray(segments) ? segments : [];
    this._isDark = Boolean(isDark);
    this._chart = null;
    this._requestUpdate = null;
  }

  attached({ chart, requestUpdate }) {
    this._chart = chart;
    this._requestUpdate = typeof requestUpdate === 'function' ? requestUpdate : null;
  }

  detached() {
    this._chart = null;
    this._requestUpdate = null;
  }

  update(segments, isDark) {
    this._segments = Array.isArray(segments) ? segments : [];
    this._isDark = Boolean(isDark);
    if (typeof this._requestUpdate === 'function') {
      this._requestUpdate();
    }
  }

  paneViews() {
    const self = this;
    return [
      {
        zOrder: () => 'bottom',
        renderer: () => ({
          draw: (target) => {
            if (!self._chart || !self._segments.length) return;
            const timeScale = self._chart.timeScale();
            if (!timeScale) return;

            target.useMediaCoordinateSpace(({ context: ctx, mediaSize }) => {
              const chartW = mediaSize.width;
              const chartH = mediaSize.height;
              if (chartW <= 0 || chartH <= 0) return;

              const barSpacing = Number(timeScale.options().barSpacing) || 14;
              const halfBar = Math.max(2, barSpacing / 2);

              for (let i = 0; i < self._segments.length; i += 1) {
                const seg = self._segments[i];
                const meta = getSessionMeta(seg.session, self._isDark);
                if (!meta) continue;

                let xStart = timeScale.logicalToCoordinate(seg.startIndex);
                let xEnd = timeScale.logicalToCoordinate(seg.endIndex);
                if (xStart === null || xEnd === null) continue;

                const left = xStart - halfBar;
                const right = xEnd + halfBar;
                if (right < -20 || left > chartW + 20) continue;

                const drawLeft = Math.max(0, left);
                const drawRight = Math.min(chartW, right);
                const drawWidth = drawRight - drawLeft;
                if (drawWidth <= 0) continue;

                // 1. Continuous full-height background band (RTH stays transparent)
                if (seg.session !== 'RTH') {
                  ctx.fillStyle = meta.bgColor;
                  ctx.fillRect(drawLeft, 0, drawWidth, chartH);
                }

                // 2. Dashed vertical session boundary line on left transition
                if (i > 0 && left >= 0 && left <= chartW) {
                  ctx.save();
                  ctx.strokeStyle = meta.dividerColor;
                  ctx.lineWidth = 1;
                  ctx.setLineDash([4, 4]);
                  ctx.beginPath();
                  ctx.moveTo(Math.round(left) + 0.5, 0);
                  ctx.lineTo(Math.round(left) + 0.5, chartH);
                  ctx.stroke();
                  ctx.restore();
                }

                // 3. Top-strip Moomoo-style Sunrise / Sun / Moon badge
                const pillY = 8;
                const pillH = 20;
                if (drawWidth < 26) continue;

                const showText = drawWidth >= 68;
                ctx.save();
                ctx.font = "700 10px 'Public Sans', -apple-system, BlinkMacSystemFont, sans-serif";
                ctx.textBaseline = 'middle';

                const labelText = meta.shortLabel;
                const textW = showText ? ctx.measureText(labelText).width : 0;
                const pillW = showText ? Math.ceil(22 + textW + 7) : 22;
                const pillX = Math.max(drawLeft + 4, Math.min(drawLeft + (drawWidth - pillW) / 2, chartW - pillW - 4));

                if (pillX + pillW <= drawRight - 1 || drawWidth >= pillW + 2) {
                  drawRoundedRect(ctx, pillX, pillY, pillW, pillH, 10);
                  ctx.fillStyle = meta.pillBg;
                  ctx.fill();
                  ctx.strokeStyle = meta.pillBorder;
                  ctx.lineWidth = 1;
                  ctx.stroke();

                  const iconCx = showText ? pillX + 11 : pillX + pillW / 2;
                  const iconCy = pillY + pillH / 2;
                  drawSessionIcon(ctx, seg.session, iconCx, iconCy, meta.badgeColor);

                  if (showText) {
                    ctx.fillStyle = meta.badgeColor;
                    ctx.fillText(labelText, pillX + 20, pillY + pillH / 2 + 0.5);
                  }
                }
                ctx.restore();
              }
            });
          },
        }),
      },
    ];
  }
}
