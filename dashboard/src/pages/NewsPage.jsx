import React, { useState, useEffect, useCallback } from 'react';
import {
  Box,
  Card,
  CardContent,
  Typography,
  TextField,
  Button,
  Chip,
  Stack,
  Alert,
  CircularProgress,
  Link,
  Divider,
  InputAdornment,
} from '@mui/material';
import SearchIcon from '@mui/icons-material/Search';
import OpenInNewIcon from '@mui/icons-material/OpenInNew';
import NewspaperIcon from '@mui/icons-material/Newspaper';
import { apiFetch } from '../utils/apiFetch';
import { formatDualDateTime } from '../utils/timeFormat';

const SOURCE_LABELS = {
  MOOMOO_OPEND: 'Moomoo OpenD',
  YAHOO_RSS: 'Yahoo Finance RSS',
  SEC_EDGAR: 'SEC EDGAR',
  GOOGLE_NEWS_RSS: 'Google News RSS',
  FINNHUB: 'Finnhub',
};

const SOURCE_ORDER = ['MOOMOO_OPEND', 'YAHOO_RSS', 'SEC_EDGAR', 'GOOGLE_NEWS_RSS', 'FINNHUB'];

function extractSymbolFromHash() {
  if (typeof window === 'undefined') return '';
  const hash = window.location.hash || '';
  const qIdx = hash.indexOf('?');
  if (qIdx === -1) return '';
  const params = new URLSearchParams(hash.slice(qIdx + 1));
  return (params.get('symbol') || '').trim().toUpperCase();
}

function isSafeHttpUrl(url) {
  return typeof url === 'string' && /^https?:\/\//i.test(url.trim());
}

function getSourceChipColor(status) {
  if (status === 'ok') return 'success';
  if (status === 'error') return 'error';
  if (status === 'not_configured') return 'warning';
  return 'default';
}

export function NewsPage() {
  const [symbolInput, setSymbolInput] = useState(() => extractSymbolFromHash() || 'US.NVDA');
  const [activeFilter, setActiveFilter] = useState('ALL');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [result, setResult] = useState(null);

  const runSearch = useCallback(async (targetSymbol) => {
    const clean = String(targetSymbol || '').trim().toUpperCase();
    if (!clean) {
      setError('Please enter a ticker symbol (e.g. NVDA or US.NVDA).');
      return;
    }
    setLoading(true);
    setError('');
    setActiveFilter('ALL');
    try {
      const res = await apiFetch(`/api/market/news/search?symbol=${encodeURIComponent(clean)}`);
      const data = await res.json();
      if (!res.ok) {
        setError(data?.error || data?.detail || `Search failed (HTTP ${res.status})`);
        setResult(null);
      } else {
        setResult(data);
      }
    } catch (err) {
      setError(err?.message || 'Failed to fetch news from Bridge.');
      setResult(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const initialFromHash = extractSymbolFromHash();
    if (initialFromHash) {
      setSymbolInput(initialFromHash);
      runSearch(initialFromHash);
    }
    const onHashChange = () => {
      const sym = extractSymbolFromHash();
      if (sym) {
        setSymbolInput(sym);
        runSearch(sym);
      }
    };
    window.addEventListener('hashchange', onHashChange);
    return () => window.removeEventListener('hashchange', onHashChange);
  }, [runSearch]);

  const handleSubmit = (e) => {
    e.preventDefault();
    const clean = symbolInput.trim().toUpperCase();
    if (typeof window !== 'undefined' && clean) {
      window.location.hash = `#/news?symbol=${encodeURIComponent(clean)}`;
    }
    runSearch(clean);
  };

  const items = Array.isArray(result?.items) ? result.items : [];
  const filteredItems = activeFilter === 'ALL'
    ? items
    : items.filter((item) => item.source === activeFilter);
  const sources = result?.sources || {};

  return (
    <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2.5 }}>
      <Card>
        <CardContent>
          <Stack direction="row" alignItems="center" spacing={1} sx={{ mb: 1 }}>
            <NewspaperIcon color="primary" />
            <Typography variant="h6" fontWeight={700}>
              Multi-Source News & SEC Filings Explorer
            </Typography>
          </Stack>
          <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
            Search available news and SEC filings across Moomoo OpenD, Yahoo Finance RSS, SEC EDGAR, Google News RSS, and Finnhub.
          </Typography>

          <Box component="form" onSubmit={handleSubmit} sx={{ display: 'flex', gap: 1.5, flexWrap: 'wrap' }}>
            <TextField
              size="small"
              label="Ticker Symbol"
              placeholder="e.g. NVDA or US.IQMX"
              value={symbolInput}
              onChange={(e) => setSymbolInput(e.target.value)}
              inputProps={{ 'data-testid': 'news-symbol-input' }}
              InputProps={{
                startAdornment: (
                  <InputAdornment position="start">
                    <SearchIcon fontSize="small" />
                  </InputAdornment>
                ),
              }}
              sx={{ minWidth: 260 }}
            />
            <Button
              type="submit"
              variant="contained"
              disabled={loading}
              data-testid="news-search-button"
              startIcon={loading ? <CircularProgress size={16} color="inherit" /> : <SearchIcon />}
            >
              {loading ? 'Searching...' : 'Search News'}
            </Button>
          </Box>
        </CardContent>
      </Card>

      {error && (
        <Alert severity="error" data-testid="news-error-alert">
          {error}
        </Alert>
      )}

      {result && (
        <Card>
          <CardContent>
            <Stack
              direction={{ xs: 'column', sm: 'row' }}
              justifyContent="space-between"
              alignItems={{ xs: 'flex-start', sm: 'center' }}
              spacing={1}
              sx={{ mb: 2 }}
            >
              <Box>
                <Typography variant="subtitle1" fontWeight={700}>
                  {result.symbol}
                  {result.company_name ? ` — ${result.company_name}` : ''}
                </Typography>
                <Typography variant="caption" color="text.secondary">
                  Total unique items: {result.total_count ?? items.length}
                </Typography>
              </Box>
            </Stack>

            <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap sx={{ mb: 2 }}>
              <Chip
                label={`All (${items.length})`}
                color={activeFilter === 'ALL' ? 'primary' : 'default'}
                variant={activeFilter === 'ALL' ? 'filled' : 'outlined'}
                onClick={() => setActiveFilter('ALL')}
                size="small"
                data-testid="source-filter-ALL"
              />
              {SOURCE_ORDER.map((srcKey) => {
                const meta = sources[srcKey] || { status: 'empty', count: 0 };
                const label = `${SOURCE_LABELS[srcKey] || srcKey}: ${meta.count ?? 0} (${meta.status})`;
                return (
                  <Chip
                    key={srcKey}
                    label={label}
                    color={activeFilter === srcKey ? 'primary' : getSourceChipColor(meta.status)}
                    variant={activeFilter === srcKey ? 'filled' : 'outlined'}
                    onClick={() => setActiveFilter(srcKey)}
                    size="small"
                    data-testid={`source-filter-${srcKey}`}
                  />
                );
              })}
            </Stack>

            <Divider sx={{ mb: 2 }} />

            {filteredItems.length === 0 ? (
              <Alert severity="info" data-testid="news-empty-state">
                No news or filings found for {result.symbol}
                {activeFilter !== 'ALL' ? ` in ${SOURCE_LABELS[activeFilter] || activeFilter}` : ''}.
              </Alert>
            ) : (
              <Stack spacing={1.5} data-testid="news-results-list">
                {filteredItems.map((item, idx) => (
                  <Box
                    key={`${item.source}-${idx}`}
                    sx={{
                      p: 1.5,
                      borderRadius: 1.5,
                      border: '1px solid',
                      borderColor: 'divider',
                      display: 'flex',
                      flexDirection: 'column',
                      gap: 0.75,
                    }}
                  >
                    <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
                      <Chip
                        label={SOURCE_LABELS[item.source] || item.source}
                        size="small"
                        color="primary"
                        variant="outlined"
                      />
                      {item.pub_date && (
                        <Typography variant="caption" color="text.secondary">
                          {formatDualDateTime(item.pub_date, { naiveTimezone: 'UTC', fallback: String(item.pub_date) })}
                        </Typography>
                      )}
                    </Stack>
                    {isSafeHttpUrl(item.url) ? (
                      <Link
                        href={item.url.trim()}
                        target="_blank"
                        rel="noopener noreferrer"
                        underline="hover"
                        sx={{
                          fontWeight: 600,
                          display: 'inline-flex',
                          alignItems: 'center',
                          gap: 0.5,
                        }}
                      >
                        <span>{item.title}</span>
                        <OpenInNewIcon sx={{ fontSize: 15, flexShrink: 0 }} />
                      </Link>
                    ) : (
                      <Typography variant="body2" fontWeight={600}>
                        {item.title}
                      </Typography>
                    )}
                  </Box>
                ))}
              </Stack>
            )}
          </CardContent>
        </Card>
      )}
    </Box>
  );
}
