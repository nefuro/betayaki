const root = new URL('../api/', import.meta.url);

export async function api(path, params = {}, options = {}) {
  const url = new URL(path, root);
  for (const [key, value] of new URLSearchParams(params)) url.searchParams.append(key, value);
  const response = await fetch(url, options);
  if (!response.ok) {
    const error = new Error(String(response.status));
    error.status = response.status;
    error.reason = (await response.json().catch(() => null))?.error;
    throw error;
  }
  return response.json();
}

export function mutate(path, method, data) {
  return api(path, {}, {method, headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data)});
}

export let metadata = api('meta');
export function refreshMeta() {
  metadata = api('meta');
  window.dispatchEvent(new Event('metadata'));
  return metadata;
}
