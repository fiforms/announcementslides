// The slideannouncer product's frontend: what it plugs into the core shell
// (docs/PRODUCTS.md, "Frontend seams"). Selected at build time by vite.config.js's
// `@product` alias.
import { api } from './api.js'
import { features, loadFeatures } from './features.js'
import Slideshow from './views/Slideshow.vue'
import MenuOverlay from './views/MenuOverlay.vue'
import SrtSink from './views/settings/SrtSink.vue'
import VideoSender from './views/settings/VideoSender.vue'
import RevelationPeering from './views/settings/RevelationPeering.vue'
import ScreenMirroring from './views/settings/ScreenMirroring.vue'
import ScreenMirroringAdvanced from './views/settings/ScreenMirroringAdvanced.vue'
import Features from './views/settings/Features.vue'
import en from './locales/en.json'
import es from './locales/es.json'

export default {
  name: 'slideannouncer',
  // This product's UI strings; merged over the core locales (add a language here too).
  messages: { en, es },
  // Mounted at /kiosk — the screen the device boots to.
  mainView: Slideshow,
  // Drawn over every route, opened by the Menu key.
  overlay: MenuOverlay,
  // Children of /settings, beyond the core ones.
  settingsRoutes: [
    { path: 'features', component: Features, meta: { railPath: '/settings/features' } },
    { path: 'airshow', component: ScreenMirroring, meta: { railPath: '/settings/airshow' } },
    { path: 'airshow-advanced', component: ScreenMirroringAdvanced, meta: { railPath: '/settings/airshow-advanced' } },
    { path: 'srt-sink', component: SrtSink, meta: { railPath: '/settings/srt-sink' } },
    { path: 'video-sender', component: VideoSender, meta: { railPath: '/settings/video-sender' } },
    { path: 'revelation', component: RevelationPeering, meta: { railPath: '/settings/revelation' } },
  ],
  // Extra rail entries (after Advanced); `t` is vue-i18n's translate.
  railCategories: (t) => [
    // Features (after Advanced), with each switched-on feature's page under it.
    { path: '/settings/features', label: t('settingsLayout.features') },
    features.airshow && { path: '/settings/airshow', label: t('settingsLayout.screenMirroring'), sub: true },
    features.airshow && { path: '/settings/airshow-advanced', label: t('settingsLayout.screenMirroringAdvanced'), sub: 2 },
    features.srtSink && { path: '/settings/srt-sink', label: t('settingsLayout.videoReceiver'), sub: true },
    features.videoSender && { path: '/settings/video-sender', label: t('settingsLayout.videoSender'), sub: true },
    features.revelation && { path: '/settings/revelation', label: t('settingsLayout.revelationPeering'), sub: true },
  ],
  // Run whenever Settings opens, to refresh whatever railCategories reads.
  loadSettings: loadFeatures,
  // The Settings PIN (null = none), for the PIN gate. Any failure throws.
  settingsPin: async () => (await api.slideshow()).settings?.settings_pin || null,
}
