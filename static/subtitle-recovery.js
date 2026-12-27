const recovery = {
  invalid_key: {
    title: "OpenSubtitles rejected the API key",
    detail: "Copy your consumer API key from OpenSubtitles, then update it and try again.",
    key: "Update API key",
  },
  auth_required: {
    title: "OpenSubtitles sign-in needs attention",
    detail: "Sign in again, or continue with your consumer API key and leave the account fields blank.",
    key: "Update sign-in",
  },
  invalid_login: {
    title: "OpenSubtitles sign-in failed",
    detail: "Check your consumer API key, username, and password. You can also clear the account fields and continue with the key.",
  },
  provider_quota: {
    title: "OpenSubtitles quota reached",
    detail: "Check your OpenSubtitles allowance and retry after it resets, or load a subtitle file.",
    retry: true,
  },
  rate_limited: {
    title: "Too many subtitle requests",
    detail: "Pause subtitle requests for a minute before retrying, or load a subtitle file.",
    retry: true,
  },
  provider_unavailable: {
    title: "OpenSubtitles is unavailable",
    detail: "Wait a moment and retry manually, or load a subtitle file to keep watching.",
    retry: true,
  },
  provider_timeout: {
    title: "OpenSubtitles took too long to respond",
    detail: "Check your connection and retry, or load a subtitle file to keep watching.",
    retry: true,
  },
  service_unavailable: {
    title: "Subtitle service is unavailable",
    detail: "Try again in a moment, or load a subtitle file to keep watching.",
    retry: true,
  },
  offline: {
    title: "You’re offline",
    detail: "Reconnect to search OpenSubtitles, or load a subtitle file to keep watching.",
    retry: true,
  },
};

const defaults = { 401: "invalid_key", 429: "provider_quota", 502: "provider_unavailable", 503: "service_unavailable", 504: "provider_timeout" };

export function describeSubtitleFailure(error) {
  const code = error.code || defaults[error.status];
  const state = Object.hasOwn(recovery, code) ? recovery[code] : null;
  if (!state) return { title: "Could not get subtitles", detail: error.message };
  let detail = state.detail;
  const seconds = error.retryAfter;
  if (state.retry && Number.isInteger(seconds) && seconds > 0 && seconds <= 86400) {
    const duration = seconds < 60 ? `${seconds} second${seconds === 1 ? "" : "s"}`
      : seconds < 3600 ? `about ${Math.ceil(seconds / 60)} minute${seconds === 60 ? "" : "s"}`
      : `about ${Math.ceil(seconds / 3600)} hour${seconds === 3600 ? "" : "s"}`;
    detail = `Wait ${duration} before retrying, or load a subtitle file.`;
  }
  return { ...state, code, detail };
}
