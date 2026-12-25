import React from 'react';
import { Box, Button, Tooltip, useTheme } from '@mui/material';

const SEGMENT_PALETTES = {
  primary: {
    stripe: '#FF6B00',
    darkText: 'rgba(255, 133, 51, 0.80)',
    darkActive: '#FF9C59',
    lightText: '#C2410C',
    lightHover: '#9A3412',
    inactiveOpacity: 0.45,
  },
  info: {
    stripe: '#38BDF8',
    darkText: 'rgba(125, 211, 252, 0.80)',
    darkActive: '#7DD3FC',
    lightText: '#0369A1',
    lightHover: '#075985',
    inactiveOpacity: 0.45,
  },
  purple: {
    stripe: '#A855F7',
    darkText: 'rgba(192, 132, 252, 0.82)',
    darkActive: '#C084FC',
    lightText: '#7E22CE',
    lightHover: '#6B21A8',
    inactiveOpacity: 0.45,
  },
  success: {
    stripe: '#00C087',
    darkText: 'rgba(38, 212, 158, 0.80)',
    darkActive: '#26D49E',
    lightText: '#007A54',
    lightHover: '#065F46',
    inactiveOpacity: 0.45,
  },
  error: {
    stripe: '#F6465D',
    darkText: 'rgba(255, 107, 127, 0.80)',
    darkActive: '#FF6B7F',
    lightText: '#B91C1C',
    lightHover: '#991B1B',
    inactiveOpacity: 0.45,
  },
  neutral: {
    stripe: '#FF6B00',
    darkText: '#8E94A0',
    darkActive: '#FF9C59',
    lightText: '#4B5563',
    lightHover: '#111827',
    inactiveOpacity: 0.25,
  },
};

export default function SegmentedTabs({
  options = [],
  value,
  onChange,
  size = 'md',
  ariaLabel,
  dataTestId,
  height,
  sx,
}) {
  const theme = useTheme();
  const isDark = theme.palette.mode === 'dark';
  const isSmall = size === 'sm';
  const hasActionItems = options.some((opt) => typeof opt.onClick === 'function');
  const containerRole = hasActionItems ? 'group' : 'tablist';

  return (
    <Box
      role={containerRole}
      aria-label={ariaLabel}
      data-testid={dataTestId}
      sx={{
        display: 'inline-flex',
        alignItems: 'stretch',
        maxWidth: '100%',
        overflowX: 'auto',
        flexWrap: 'nowrap',
        borderRadius: isSmall ? 1.75 : 2,
        border: '1px solid',
        borderColor: 'divider',
        bgcolor: 'background.default',
        ...(height ? { height } : {}),
        '&::-webkit-scrollbar': { height: 0 },
        scrollbarWidth: 'none',
        ...sx,
      }}
    >
      {options.map((opt, idx) => {
        const key = opt.value ?? opt.id ?? idx;
        const palette = SEGMENT_PALETTES[opt.color] || SEGMENT_PALETTES.neutral;
        const isAction = typeof opt.onClick === 'function';
        const isActive = opt.active !== undefined ? Boolean(opt.active) : (!isAction && opt.value === value);
        const isLast = idx === options.length - 1;

        const restingColor = isDark
          ? (isActive ? palette.darkActive : palette.darkText)
          : palette.lightText;
        const hoverColor = isDark ? palette.darkActive : palette.lightHover;
        const activeBg = isDark ? theme.palette.background.elevated : theme.palette.background.paper;
        const hoverBg = isActive
          ? activeBg
          : (isDark ? 'rgba(255, 255, 255, 0.05)' : 'rgba(0, 0, 0, 0.05)');

        const handleClick = (e) => {
          if (typeof opt.onClick === 'function') {
            opt.onClick(e);
            return;
          }
          if (typeof onChange === 'function') {
            onChange(opt.value, e);
          }
        };

        const btn = (
          <Button
            key={opt.tooltip ? undefined : key}
            id={opt.id}
            data-testid={opt.testId}
            variant="text"
            disabled={Boolean(opt.disabled)}
            role={hasActionItems ? undefined : 'tab'}
            aria-selected={hasActionItems ? undefined : isActive}
            aria-pressed={hasActionItems && opt.active !== undefined ? isActive : undefined}
            onClick={handleClick}
            sx={{
              position: 'relative',
              flexShrink: 0,
              whiteSpace: 'nowrap',
              textTransform: 'none',
              borderRadius: 0,
              minWidth: opt.minWidth ?? (isSmall ? 34 : 'auto'),
              px: isSmall ? 1.25 : 1.75,
              py: isSmall ? 0.5 : 0.95,
              fontSize: isSmall ? '0.75rem' : '0.8125rem',
              fontWeight: isActive ? 700 : 600,
              lineHeight: 1.25,
              boxShadow: 'none',
              color: restingColor,
              bgcolor: isActive ? activeBg : 'transparent',
              borderRight: isLast ? 'none' : '1px solid',
              borderRightColor: isDark ? 'rgba(42, 45, 53, 0.75)' : theme.palette.divider,
              transition: 'background-color 0.15s ease, color 0.15s ease',
              '&::before': {
                content: '""',
                position: 'absolute',
                top: 0,
                left: 0,
                right: 0,
                height: isActive ? '3px' : '2px',
                backgroundColor: palette.stripe,
                opacity: isActive ? 1 : palette.inactiveOpacity,
                transition: 'height 0.15s ease, opacity 0.15s ease',
              },
              '&:hover': {
                bgcolor: hoverBg,
                color: hoverColor,
                boxShadow: 'none',
                '&::before': {
                  opacity: isActive ? 1 : 0.75,
                },
              },
              ...(opt.sx || {}),
            }}
          >
            {opt.label}
          </Button>
        );

        if (opt.tooltip) {
          return (
            <Tooltip key={key} title={opt.tooltip} arrow>
              {opt.disabled ? (
                <span style={{ display: 'inline-flex', flexShrink: 0 }}>{btn}</span>
              ) : (
                btn
              )}
            </Tooltip>
          );
        }

        return btn;
      })}
    </Box>
  );
}
