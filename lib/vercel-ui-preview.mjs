// Only Vercel's built-in Preview target may omit a database.
/** @param {Record<string, string | undefined>} env */
export function isVercelUiPreview(env = process.env) {
 return env.VERCEL === '1' && env.VERCEL_ENV === 'preview' &&
  (!env.VERCEL_TARGET_ENV || env.VERCEL_TARGET_ENV === 'preview') &&
  !env.DATABASE_URL?.trim();
}
