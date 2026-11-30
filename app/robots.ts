import type {MetadataRoute} from 'next';

export default function robots():MetadataRoute.Robots {
 if(process.env.WHARF_ENVIRONMENT==='staging'||process.env.VERCEL_ENV==='preview')return {rules:{userAgent:'*',disallow:'/'}};
 return {rules:{userAgent:'*',allow:'/',disallow:['/api/','/agent/','/slack/join/']},sitemap:'https://wharfmeetings.com/sitemap.xml'};
}
