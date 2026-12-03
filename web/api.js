const root = new URL('../api/', import.meta.url);

export async function api(path, params = {}) {
  const url = new URL(path, root);
  url.search = new URLSearchParams(params);
  const response = await fetch(url);
  if (!response.ok) throw new Error(String(response.status));
  return response.json();
}

export const metadata = api('meta');
