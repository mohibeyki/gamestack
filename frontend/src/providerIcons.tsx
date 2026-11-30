import { ComponentType } from 'react';

// Brand marks from Simple Icons (CC0), 24x24 viewBox. Add an entry here to give a new provider an icon.
const mark = (path: string): ComponentType<{ size?: number }> => function ProviderMark({ size = 20 }) {
  return <svg className="provider-icon" width={size} height={size} viewBox="0 0 24 24" fill="currentColor" aria-hidden="true" focusable="false"><path d={path} /></svg>;
};

export const PROVIDER_ICONS: Record<string, ComponentType<{ size?: number }>> = {
  discord: mark('M20.317 4.3698a19.7913 19.7913 0 00-4.8851-1.5152.0741.0741 0 00-.0785.0371c-.211.3753-.4447.8648-.6083 1.2495-1.8447-.2762-3.68-.2762-5.4868 0-.1636-.3933-.4058-.8742-.6177-1.2495a.077.077 0 00-.0785-.037 19.7363 19.7363 0 00-4.8852 1.515.0699.0699 0 00-.0321.0277C.5334 9.0458-.319 13.5799.0992 18.0578a.0824.0824 0 00.0312.0561c2.0528 1.5076 4.0413 2.4228 5.9929 3.0294a.0777.0777 0 00.0842-.0276c.4616-.6304.8731-1.2952 1.226-1.9942a.076.076 0 00-.0416-.1057c-.6528-.2476-1.2743-.5495-1.8722-.8923a.077.077 0 01-.0076-.1277c.1258-.0943.2517-.1923.3718-.2914a.0743.0743 0 01.0776-.0105c3.9278 1.7933 8.18 1.7933 12.0614 0a.0739.0739 0 01.0785.0095c.1202.099.246.1981.3728.2924a.077.077 0 01-.0066.1276 12.2986 12.2986 0 01-1.873.8914.0766.0766 0 00-.0407.1067c.3604.698.7719 1.3628 1.225 1.9932a.076.076 0 00.0842.0286c1.961-.6067 3.9495-1.5219 6.0023-3.0294a.077.077 0 00.0313-.0552c.5004-5.177-.8382-9.6739-3.5485-13.6604a.061.061 0 00-.0312-.0286zM8.02 15.3312c-1.1825 0-2.1569-1.0857-2.1569-2.419 0-1.3332.9555-2.4189 2.157-2.4189 1.2108 0 2.1757 1.0952 2.1568 2.419 0 1.3332-.9555 2.4189-2.1569 2.4189zm7.9748 0c-1.1825 0-2.1569-1.0857-2.1569-2.419 0-1.3332.9554-2.4189 2.1569-2.4189 1.2108 0 2.1757 1.0952 2.1568 2.419 0 1.3332-.946 2.4189-2.1568 2.4189Z'),
  steam: mark('M11.979 0C5.678 0 .511 4.86.022 11.037l6.432 2.658c.545-.371 1.203-.59 1.912-.59.063 0 .125.004.188.006l2.861-4.142V8.91c0-2.495 2.028-4.524 4.524-4.524 2.494 0 4.524 2.031 4.524 4.527s-2.03 4.525-4.524 4.525h-.105l-4.076 2.911c0 .052.004.105.004.159 0 1.875-1.515 3.396-3.39 3.396-1.635 0-3.016-1.173-3.331-2.727L.436 15.27C1.862 20.307 6.486 24 11.979 24c6.627 0 11.999-5.373 11.999-12S18.605 0 11.979 0zM7.54 18.21l-1.473-.61c.262.543.714.999 1.314 1.25 1.297.539 2.793-.076 3.332-1.375.263-.63.264-1.319.005-1.949s-.75-1.121-1.377-1.383c-.624-.26-1.29-.249-1.878-.03l1.523.63c.956.4 1.409 1.5 1.009 2.455-.397.957-1.497 1.41-2.454 1.012H7.54zm11.415-9.303c0-1.662-1.353-3.015-3.015-3.015-1.665 0-3.015 1.353-3.015 3.015 0 1.665 1.35 3.015 3.015 3.015 1.663 0 3.015-1.35 3.015-3.015zm-5.273-.005c0-1.252 1.013-2.266 2.265-2.266 1.249 0 2.266 1.014 2.266 2.266 0 1.251-1.017 2.265-2.266 2.265-1.253 0-2.265-1.014-2.265-2.265z'),
  playstation: mark('M8.984 2.596v17.547l3.915 1.261V6.688c0-.69.304-1.151.794-.991.636.18.76.814.76 1.505v5.875c2.441 1.193 4.362-.002 4.362-3.153 0-3.237-1.126-4.675-4.438-5.827-1.307-.44-3.73-1.186-5.393-1.5zm4.572 17.058l5.832-2.1c.658-.24.758-.58.226-.756-.54-.178-1.51-.126-2.172.116l-3.886 1.38v-2.066l.22-.075s1.117-.396 2.69-.57c1.57-.176 3.495.024 5.006.595 1.7.543 1.89 1.34 1.463 1.884-.43.545-1.485.94-1.485.94l-7.894 2.857v-2.205zM1.426 18.914c-1.62-.457-1.89-1.4-1.15-1.95.682-.505 1.84-.886 1.84-.886l4.79-1.7v2.07l-3.447 1.23c-.627.222-.725.52-.21.69.515.17 1.446.12 2.074-.1l1.584-.56v1.86c-.108.02-.228.04-.346.06-1.59.264-3.28.15-5.135-.714z'),
};

const GogBadge = ({ size = 20 }: { size?: number }) => <svg className="provider-icon" width={size} height={size} viewBox="0 0 24 24" aria-hidden="true" focusable="false">
  <rect width="24" height="24" rx="5" fill="#86328a" /><text x="12" y="15.5" textAnchor="middle" fontFamily="Arial, Helvetica, sans-serif" fontSize="9.5" fontWeight="700" fill="#fff">GOG</text></svg>;
PROVIDER_ICONS.gog = GogBadge;

const NintendoBadge = ({ size = 20 }: { size?: number }) => <svg className="provider-icon" width={size} height={size} viewBox="0 0 24 24" aria-hidden="true" focusable="false">
  <rect width="24" height="24" rx="6" fill="#e60012" /><rect x="7" y="5" width="10" height="14" rx="2.5" fill="none" stroke="#fff" strokeWidth="1.6" /><circle cx="10.2" cy="9.2" r="1.3" fill="#fff" /><circle cx="13.8" cy="14.8" r="1.3" fill="#fff" /></svg>;
PROVIDER_ICONS.nintendo = NintendoBadge;

const XboxBadge = ({ size = 20 }: { size?: number }) => <svg className="provider-icon" width={size} height={size} viewBox="0 0 24 24" aria-hidden="true" focusable="false">
  <rect width="24" height="24" rx="6" fill="#107c10" /><circle cx="12" cy="12" r="6.6" fill="none" stroke="#fff" strokeWidth="1.6" /><path d="M8.6 8.6l6.8 6.8M15.4 8.6l-6.8 6.8" stroke="#fff" strokeWidth="1.6" strokeLinecap="round" /></svg>;
PROVIDER_ICONS.xbox = XboxBadge;

/** The provider's icon, or nothing when it has none. */
export function ProviderIcon({ provider, size }: { provider: string; size?: number }) {
  const Icon = PROVIDER_ICONS[provider];
  return Icon ? <Icon size={size} /> : null;
}
