import type {MetadataRoute} from 'next';

export default function sitemap():MetadataRoute.Sitemap {
 if(process.env.WHARF_ENVIRONMENT==='staging'||process.env.VERCEL_ENV==='preview')return [];
 return ['/','/slack','/discord','/agents','/support','/privacy','/terms'].map(path=>({url:new URL(path,'https://wharfmeetings.com').href}));
}
