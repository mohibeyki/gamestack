type Handler = (url: string, init?: RequestInit) => Promise<Response>;

export const withLocalSession = (handler: Handler): Handler => async (url, init) =>
  url === '/api/auth/me' ? new Response(JSON.stringify({ auth: 'none', user: null }), { status: 200 }) : handler(url, init);
