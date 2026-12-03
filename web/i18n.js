let messages;
export async function language(locale) {
  const response = await fetch(new URL(`./locales/${locale}.json`, import.meta.url));
  messages = await response.json();
  document.documentElement.lang = locale;
}
export function t(key, vars = {}) {
  return (Object.hasOwn(messages, key) ? messages[key] : key).replace(/\{(\w+)\}/g, (_, name) => vars[name]);
}
