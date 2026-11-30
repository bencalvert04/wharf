import type { NextConfig } from "next";

import {isVercelUiPreview} from './lib/vercel-ui-preview.mjs';

const nextConfig: NextConfig = {
  env: {WHARF_UI_ONLY_PREVIEW: isVercelUiPreview() ? '1' : '0'},
  experimental: {agentUpgrade: 'security'},
  async headers(){return [{source:'/:path*',headers:[{key:'Referrer-Policy',value:'no-referrer'}]},{source:'/',headers:[{key:'Link',value:'</llms.txt>; rel="describedby"; type="text/plain", </api/agent>; rel="service-desc"; type="application/json", </openapi.json>; rel="service-desc"; type="application/vnd.oai.openapi+json"'}]}]}
};

export default nextConfig;
