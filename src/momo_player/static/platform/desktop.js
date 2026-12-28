// pywebview injects the API asynchronously. Resolve it when handling the action.
export function desktopApi() {
  return window.pywebview?.api;
}

export function desktopPathBasename(value) {
  const path = String(value ?? '').replace(/[\\/]+$/, '');
  const separator = Math.max(path.lastIndexOf('/'), path.lastIndexOf('\\'));
  return separator >= 0 ? path.slice(separator + 1) : path;
}
