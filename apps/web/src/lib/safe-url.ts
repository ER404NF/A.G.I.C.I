// Links that leave the app come from data (a filing's document URL, an event's source). Only an
// https URL is ever rendered as a link; anything else (a javascript: or data: URL, a relative path,
// garbage) is dropped and the UI says there is no link, rather than rendering a hazard.
export function safeExternalUrl(href: string | null | undefined): string | null {
  if (!href) return null
  try {
    return new URL(href).protocol === 'https:' ? href : null
  } catch {
    return null
  }
}
