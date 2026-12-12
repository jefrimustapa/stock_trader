import { createTheme } from '@mui/material/styles';

export const getMoomooTokens = (mode = 'dark') => {
  const isDark = mode !== 'light';
  return {
    primary: {
      main: '#FF6B00',
      light: '#FF8533',
      dark: '#E05E00',
      contrastText: '#FFFFFF',
      soft: 'rgba(255, 107, 0, 0.12)',
    },
    secondary: {
      main: isDark ? '#8E94A0' : '#4B5563',
      light: isDark ? '#A8AEBA' : '#6B7280',
      dark: isDark ? '#5A606D' : '#374151',
      contrastText: '#FFFFFF',
      soft: isDark ? 'rgba(142, 148, 160, 0.14)' : 'rgba(107, 114, 128, 0.12)',
    },
    success: {
      main: isDark ? '#00C087' : '#00B87C',
      light: isDark ? '#26D49E' : '#10D190',
      dark: isDark ? '#009E6E' : '#009966',
      contrastText: '#FFFFFF',
      soft: isDark ? 'rgba(0, 192, 135, 0.14)' : 'rgba(0, 184, 124, 0.12)',
    },
    warning: {
      main: isDark ? '#FFAB00' : '#F59E0B',
      light: isDark ? '#FFBE33' : '#FBBF24',
      dark: isDark ? '#CC8900' : '#D97706',
      contrastText: '#FFFFFF',
      soft: isDark ? 'rgba(255, 171, 0, 0.16)' : 'rgba(245, 158, 11, 0.14)',
    },
    error: {
      main: isDark ? '#F6465D' : '#E63950',
      light: isDark ? '#FF6B7F' : '#F05B6F',
      dark: isDark ? '#D12B42' : '#C8233B',
      contrastText: '#FFFFFF',
      soft: isDark ? 'rgba(246, 70, 93, 0.14)' : 'rgba(230, 57, 80, 0.12)',
    },
    info: {
      main: isDark ? '#38BDF8' : '#0EA5E9',
      light: isDark ? '#7DD3FC' : '#38BDF8',
      dark: isDark ? '#0284C7' : '#0369A1',
      contrastText: '#FFFFFF',
      soft: isDark ? 'rgba(56, 189, 248, 0.14)' : 'rgba(14, 165, 233, 0.12)',
    },
    surface: {
      app: isDark ? '#121316' : '#F4F5F7',
      card: isDark ? '#1B1D22' : '#FFFFFF',
      elevated: isDark ? '#24272F' : '#F9FAFB',
      hover: isDark ? '#24272F' : '#F0F2F5',
      border: isDark ? '#2A2D35' : '#E5E7EB',
      terminal: isDark ? '#0D0E11' : '#111318',
      textPrimary: isDark ? '#F3F4F6' : '#111827',
      textSecondary: isDark ? '#8E94A0' : '#4B5563',
      textMuted: isDark ? '#5A606D' : '#9CA3AF',
    },
  };
};

export const moomooTokens = getMoomooTokens('dark');
// Backward-compatible alias for components migrating from Sneat
export const sneatTokens = moomooTokens;

export const getTheme = (mode = 'dark') => {
  const resolvedMode = mode === 'light' ? 'light' : 'dark';
  const isDark = resolvedMode === 'dark';
  const tokens = getMoomooTokens(resolvedMode);

  return createTheme({
    palette: {
      mode: resolvedMode,
      primary: tokens.primary,
      secondary: tokens.secondary,
      success: tokens.success,
      warning: tokens.warning,
      error: tokens.error,
      info: tokens.info,
      background: {
        default: tokens.surface.app,
        paper: tokens.surface.card,
        elevated: tokens.surface.elevated,
        hover: tokens.surface.hover,
      },
      text: {
        primary: tokens.surface.textPrimary,
        secondary: tokens.surface.textSecondary,
        disabled: tokens.surface.textMuted,
      },
      divider: tokens.surface.border,
      action: {
        hover: tokens.surface.hover,
        selected: tokens.primary.soft,
      },
    },
    typography: {
      fontFamily: '"Public Sans", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif',
      h1: { fontWeight: 700, letterSpacing: '-0.025em' },
      h2: { fontWeight: 700, letterSpacing: '-0.025em' },
      h3: { fontWeight: 700, letterSpacing: '-0.02em' },
      h4: { fontWeight: 700, letterSpacing: '-0.02em' },
      h5: { fontWeight: 600, letterSpacing: '-0.015em' },
      h6: { fontWeight: 600, letterSpacing: '-0.015em' },
      subtitle1: { fontWeight: 500, letterSpacing: '-0.01em' },
      subtitle2: { fontWeight: 500 },
      body1: { fontWeight: 400 },
      body2: { fontWeight: 400 },
      button: { fontWeight: 600, textTransform: 'none' },
    },
    shape: {
      borderRadius: 10,
    },
    components: {
      MuiCssBaseline: {
        styleOverrides: {
          body: {
            backgroundColor: 'var(--mm-bg-app)',
            color: 'var(--mm-text-primary)',
            scrollbarColor: 'var(--mm-scrollbar-thumb) var(--mm-scrollbar-track)',
            '&::-webkit-scrollbar, & *::-webkit-scrollbar': {
              width: 8,
              height: 8,
              backgroundColor: 'var(--mm-scrollbar-track)',
            },
            '&::-webkit-scrollbar-thumb, & *::-webkit-scrollbar-thumb': {
              borderRadius: 4,
              backgroundColor: 'var(--mm-scrollbar-thumb)',
            },
            '&::-webkit-scrollbar-thumb:hover, & *::-webkit-scrollbar-thumb:hover': {
              backgroundColor: 'var(--mm-scrollbar-thumb-hover)',
            },
          },
          'input:-webkit-autofill, input:-webkit-autofill:hover, input:-webkit-autofill:focus, input:-webkit-autofill:active': {
            WebkitBoxShadow: `0 0 0 1000px ${tokens.surface.elevated} inset !important`,
            WebkitTextFillColor: `${tokens.surface.textPrimary} !important`,
            caretColor: tokens.surface.textPrimary,
            transition: 'background-color 5000s ease-in-out 0s',
          },
        },
      },
      MuiPaper: {
        styleOverrides: {
          root: {
            backgroundImage: 'none',
            backgroundColor: tokens.surface.card,
          },
        },
      },
      MuiCard: {
        styleOverrides: {
          root: {
            backgroundColor: tokens.surface.card,
            border: `1px solid ${tokens.surface.border}`,
            boxShadow: isDark
              ? '0 2px 12px 0 rgba(0, 0, 0, 0.28)'
              : '0 1px 3px 0 rgba(17, 24, 39, 0.06), 0 1px 2px -1px rgba(17, 24, 39, 0.04)',
            borderRadius: 10,
          },
        },
      },
      MuiButton: {
        styleOverrides: {
          root: {
            textTransform: 'none',
            fontWeight: 600,
            borderRadius: 8,
            boxShadow: 'none',
            '&:hover': {
              boxShadow: 'none',
            },
          },
          containedPrimary: {
            backgroundColor: '#FF6B00',
            color: '#FFFFFF',
            boxShadow: '0 2px 6px 0 rgba(255, 107, 0, 0.35)',
            '&:hover': {
              backgroundColor: '#FF8533',
              boxShadow: '0 4px 12px 0 rgba(255, 107, 0, 0.45)',
            },
            '&:active': {
              backgroundColor: '#E05E00',
            },
          },
        },
      },
      MuiChip: {
        styleOverrides: {
          root: {
            borderRadius: 6,
            fontWeight: 600,
          },
        },
      },
      MuiOutlinedInput: {
        styleOverrides: {
          root: {
            borderRadius: 8,
            backgroundColor: tokens.surface.elevated,
            '& .MuiOutlinedInput-notchedOutline': {
              borderColor: tokens.surface.border,
            },
            '&:hover .MuiOutlinedInput-notchedOutline': {
              borderColor: tokens.surface.textMuted,
            },
            '&.Mui-focused .MuiOutlinedInput-notchedOutline': {
              borderColor: '#FF6B00',
            },
          },
          input: {
            '&:-webkit-autofill': {
              WebkitBoxShadow: `0 0 0 1000px ${tokens.surface.elevated} inset !important`,
              WebkitTextFillColor: `${tokens.surface.textPrimary} !important`,
              caretColor: tokens.surface.textPrimary,
              borderRadius: 'inherit',
              transition: 'background-color 5000s ease-in-out 0s',
            },
            '&:-webkit-autofill:hover': {
              WebkitBoxShadow: `0 0 0 1000px ${tokens.surface.elevated} inset !important`,
              WebkitTextFillColor: `${tokens.surface.textPrimary} !important`,
            },
            '&:-webkit-autofill:focus': {
              WebkitBoxShadow: `0 0 0 1000px ${tokens.surface.elevated} inset !important`,
              WebkitTextFillColor: `${tokens.surface.textPrimary} !important`,
            },
            '&:-webkit-autofill:active': {
              WebkitBoxShadow: `0 0 0 1000px ${tokens.surface.elevated} inset !important`,
              WebkitTextFillColor: `${tokens.surface.textPrimary} !important`,
            },
          },
        },
      },
      MuiTableCell: {
        styleOverrides: {
          root: {
            borderColor: tokens.surface.border,
            fontVariantNumeric: 'tabular-nums',
          },
          head: {
            backgroundColor: tokens.surface.elevated,
            color: tokens.surface.textSecondary,
            fontWeight: 700,
            fontSize: '0.75rem',
            letterSpacing: '0.05em',
            textTransform: 'uppercase',
          },
        },
      },
      MuiTableRow: {
        styleOverrides: {
          root: {
            '&.MuiTableRow-hover:hover': {
              backgroundColor: tokens.surface.hover,
            },
          },
        },
      },
      MuiDialog: {
        styleOverrides: {
          paper: {
            backgroundColor: tokens.surface.card,
            backgroundImage: 'none',
            border: `1px solid ${tokens.surface.border}`,
            boxShadow: isDark
              ? '0 16px 40px -8px rgba(0, 0, 0, 0.55)'
              : '0 16px 40px -8px rgba(17, 24, 39, 0.18)',
            borderRadius: 10,
          },
        },
      },
      MuiDrawer: {
        styleOverrides: {
          paper: {
            backgroundColor: tokens.surface.card,
            backgroundImage: 'none',
            borderColor: tokens.surface.border,
          },
        },
      },
      MuiTabs: {
        styleOverrides: {
          indicator: {
            backgroundColor: '#FF6B00',
          },
        },
      },
      MuiTab: {
        styleOverrides: {
          root: {
            textTransform: 'none',
            fontWeight: 600,
            '&.Mui-selected': {
              color: '#FF6B00',
            },
          },
        },
      },
      MuiSwitch: {
        styleOverrides: {
          switchBase: {
            '&.Mui-checked': {
              color: '#FF6B00',
              '& + .MuiSwitch-track': {
                backgroundColor: '#FF6B00',
              },
            },
          },
        },
      },
    },
  });
};

export const darkTheme = getTheme('dark');
export const lightTheme = getTheme('light');
