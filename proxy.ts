import {NextResponse, type NextRequest} from 'next/server';

const previewPages = new Set(['/', '/slack', '/discord', '/agents', '/support', '/privacy', '/terms', '/robots.txt', '/sitemap.xml']);
const previewAssets = new Set(['/favicon.ico', '/anchor-8d879d4c.png', '/apple-touch-icon.png', '/favicon.png', '/favicon.svg', '/slack/wharf-avatar.png', '/identity/google.png', '/identity/microsoft.svg']);

export function proxy(request: NextRequest) {
 if(process.env.WHARF_UI_ONLY_PREVIEW !== '1') return NextResponse.next();
 // Allow only read-only marketing pages and assets. In particular, never
 // accept webhooks, OAuth callbacks, server actions, or calendar API traffic.
 const pathname = request.nextUrl.pathname;
 if((request.method === 'GET' || request.method === 'HEAD') &&
    (previewPages.has(pathname) || previewAssets.has(pathname) ||
      pathname.startsWith('/_next/static/'))) return NextResponse.next();
 return new NextResponse('This UI-only preview cannot perform live operations.', {
  status: 503,
  headers: {'Cache-Control':'no-store','Retry-After':'3600','X-Robots-Tag':'noindex'},
 });
}
