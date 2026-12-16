type Handler = (url: string, init?: RequestInit) => Promise<Response>;

/** Wraps a test's fetch handler so the sign-in check answers "sign-in is off" and the page under test opens. */
export const withLocalSession = (handler: Handler): Handler => async (url, init) =>
  url === '/api/auth/me' ? new Response(JSON.stringify({ auth: 'none', user: null }), { status: 200 }) : handler(url, init);
