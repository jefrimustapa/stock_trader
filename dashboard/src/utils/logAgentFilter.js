export const AGENT_FILTER_OPTIONS = [
  {
    id: 'dispatcher',
    label: 'L1: Dispatcher',
    regex: /\[Dispatcher\]/i,
    text: '#bc8cff',
    bg: 'rgba(188, 140, 255, 0.15)',
    border: 'rgba(188, 140, 255, 0.35)',
  },
  {
    id: 'tariq',
    label: 'L1: Tariq',
    regex: /\[Tariq\]/i,
    text: '#bc8cff',
    bg: 'rgba(188, 140, 255, 0.15)',
    border: 'rgba(188, 140, 255, 0.35)',
  },
  {
    id: 'nawwar',
    label: 'L1: Nawwar',
    regex: /\[Nawwar\]/i,
    text: '#bc8cff',
    bg: 'rgba(188, 140, 255, 0.15)',
    border: 'rgba(188, 140, 255, 0.35)',
  },
  {
    id: 'haziq',
    label: 'L2: Haziq',
    regex: /\[Haziq\]/i,
    text: '#d29922',
    bg: 'rgba(210, 153, 34, 0.15)',
    border: 'rgba(210, 153, 34, 0.35)',
  },
  {
    id: 'danial',
    label: 'L3: Danial',
    regex: /(?:\[Danial\]|\bAudit Danial\b)/i,
    text: '#3fb950',
    bg: 'rgba(63, 185, 80, 0.15)',
    border: 'rgba(63, 185, 80, 0.35)',
  },
  {
    id: 'bridge_order',
    label: 'L4: Bridge / Order',
    regex: /(?:\[(?:BridgeL4|Bridge|Order)\]|Order placed)/i,
    text: '#58a6ff',
    bg: 'rgba(88, 166, 255, 0.15)',
    border: 'rgba(88, 166, 255, 0.35)',
  },
  {
    id: 'exit_sentinel',
    label: 'Exit Sentinel',
    regex: /(?:\[Exit\s*Sentinel\]|\bEXIT SENTINEL\b)/i,
    text: '#f0883e',
    bg: 'rgba(240, 136, 62, 0.15)',
    border: 'rgba(240, 136, 62, 0.35)',
  },
];

const OPTION_BY_ID = Object.fromEntries(AGENT_FILTER_OPTIONS.map((opt) => [opt.id, opt]));

/**
 * Toggle an agent filter id in the multi-select array.
 * Passing 'all' or an empty/unknown id resets selection to [] (All).
 */
export function toggleAgentSelection(selectedAgents, agentId) {
  if (!agentId || agentId === 'all' || !OPTION_BY_ID[agentId]) {
    return [];
  }
  const current = Array.isArray(selectedAgents) ? selectedAgents : [];
  if (current.includes(agentId)) {
    return current.filter((id) => id !== agentId);
  }
  return [...current, agentId];
}

/**
 * Check if a log message matches any of the selected agent filters.
 */
export function matchesAgentFilter(message, selectedAgents) {
  if (!Array.isArray(selectedAgents) || selectedAgents.length === 0) {
    return true;
  }
  if (!message || typeof message !== 'string') {
    return false;
  }
  return selectedAgents.some((agentId) => {
    const opt = OPTION_BY_ID[agentId];
    return opt ? opt.regex.test(message) : false;
  });
}

/**
 * Filter log entries by selected agents when viewing the Bridge container.
 * Non-Bridge containers bypass agent filtering.
 */
export function filterLogsByAgents(logs, selectedAgents, selectedContainer = 'bridge') {
  if (!Array.isArray(logs)) {
    return [];
  }
  if (selectedContainer !== 'bridge') {
    return logs;
  }
  if (!Array.isArray(selectedAgents) || selectedAgents.length === 0) {
    return logs;
  }
  return logs.filter((item) => matchesAgentFilter(item && item.message, selectedAgents));
}

/**
 * Determine if any agent, log level, or keyword filter is currently active.
 */
export function hasActiveFilters({ selectedAgents, logLevel, searchTerm, selectedContainer = 'bridge' } = {}) {
  const agentActive =
    selectedContainer === 'bridge' &&
    Array.isArray(selectedAgents) &&
    selectedAgents.length > 0;
  const levelActive = Boolean(logLevel && logLevel !== 'ALL');
  const searchActive = typeof searchTerm === 'string' && searchTerm.trim().length > 0;
  return agentActive || levelActive || searchActive;
}
