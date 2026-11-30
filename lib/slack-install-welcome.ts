import {slackDM} from './slack-client.ts';
import {withSlackWorkspace,type SlackWorkspace} from './slack-context.ts';

type Installation=SlackWorkspace&{installedBy:string};

export const slackWelcomeText='Wharf is installed. Add it to a public channel or group DM with the people you want to meet, then try:\n> @Wharf schedule 30 minutes tomorrow afternoon\nStart each meeting in its own thread. Only the requester can confirm booking.';

export async function sendSlackInstallWelcome(installation:Installation,dm=slackDM) {
 return withSlackWorkspace(installation,()=>dm(installation.installedBy,slackWelcomeText));
}
