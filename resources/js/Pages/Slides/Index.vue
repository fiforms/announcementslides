<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue';
import { router, usePage } from '@inertiajs/vue3';
import PublicLayout from '@/Layouts/PublicLayout.vue';
import SlideCard from '@/Components/SlideCard.vue';
import Dropdown from '@/Components/Dropdown.vue';
import SlideshowModal from '@/Components/SlideshowModal.vue';
import RevelationInfoModal from '@/Components/RevelationInfoModal.vue';
import SlideLightbox from '@/Components/SlideLightbox.vue';
import { useLightbox } from '@/Composables/useLightbox.js';
import { useI18n } from 'vue-i18n';
import { groupShows } from '@/Composables/showFolders';

const { t, locale } = useI18n();

const props = defineProps({
    slides: { type: Array, default: () => [] },
    languages: { type: Array, default: () => [] },
    selectedLanguage: { type: String, default: null },
    entityId: { type: Number, default: null },
    showToken: { type: String, default: null },
    promoToken: { type: String, default: null },
    playMode: { type: String, default: 'sequence' },
    playTitle: { type: String, default: null },
    // The viewed show's delay (seconds per slide); a slide may carry its own.
    delaySeconds: { type: Number, default: 12 },
    frame: { type: Object, default: null },
    availableShows: { type: Array, default: () => [] },
    initialSlide: { type: Object, default: null },
    // Media larger than this is left out of ZIP downloads (0 = no limit).
    zipMaxMediaBytes: { type: Number, default: 0 },
    // Media larger than this is linked, not embedded, in .revel downloads.
    revelationLinkMediaBytes: { type: Number, default: 0 },
});

// The Main Show / Global Board are system shows: their names are translated
// at display time instead of using the stored (English) name.
const showLabel = (show) => show.system ? t(`shows.${show.system}`) : show.name;

// Global View also lists every live promo (a globally-distributed one-off
// show), which is addressed by ?promo= rather than ?show= since every
// site holds its own copy of it. Both use public tokens, never database ids.
const showKey = (show) => show.promo ? `promo-${show.promo}` : `show-${show.token}`;
// "Channels/3ABN" is listed as "3ABN" under a "Channels" group; system shows (main, global) never are.
const groupedShows = computed(() => groupShows(props.availableShows, { foldable: (s) => !s.system }));
const selectedShowKey = computed(() => props.promoToken ? `promo-${props.promoToken}` : `show-${props.showToken}`);

const currentLanguageCode = computed(() => props.selectedLanguage || locale.value);

// Reload the dashboard preserving the current entity / language / show state,
// overriding whichever value changed.
function reloadWith(overrides = {}) {
    const params = {
        language: currentLanguageCode.value,
        ...(props.entityId ? { entity_id: props.entityId } : {}),
        ...(props.promoToken ? { promo: props.promoToken } : props.showToken ? { show: props.showToken } : {}),
        ...overrides,
    };
    // An override of null drops that param (e.g. leaving a promo for a show).
    const query = Object.fromEntries(Object.entries(params).filter(([, v]) => v != null));
    router.get(route('slides.index'), query, { preserveScroll: true });
}

function changeLanguage(code) {
    reloadWith({ language: code });
}

function changeShow(key) {
    const show = props.availableShows.find(s => showKey(s) === key);
    reloadWith(show.promo ? { promo: show.promo, show: null } : { show: show.token, promo: null });
}

const selectedIds = ref(new Set());

function toggleSelect(id) {
    if (selectedIds.value.has(id)) {
        selectedIds.value.delete(id);
    } else {
        selectedIds.value.add(id);
    }
    // Force reactivity
    selectedIds.value = new Set(selectedIds.value);
}

function selectAll() {
    selectedIds.value = new Set(props.slides.map(s => s.id));
}

function clearSelection() {
    selectedIds.value = new Set();
}

// Downloads name slides by their public token, never the database id.
const selectedTokens = () => props.slides.filter(s => selectedIds.value.has(s.id)).map(s => s.token).join(',');

const hasSelection = computed(() => selectedIds.value.size > 0);

// Slides with large media that a download handles specially, shown as a
// notice when the download starts. The server applies the same size rules:
// a ZIP leaves them out (and lists them in the archive); a .revel links them
// through REVELation's media library instead of embedding them.
const largeMedia = ref({ kind: null, slides: [], max: 0 });

function noteLargeMedia(kind, list) {
    const max = kind === 'zip' ? props.zipMaxMediaBytes : props.revelationLinkMediaBytes;
    const slides = max > 0 ? list.filter(s => (s.file_size ?? 0) > max) : [];
    largeMedia.value = { kind: slides.length ? kind : null, slides, max };
}

function formatMegabytes(bytes) {
    return `${Math.round(bytes / 1024 / 1024 * 10) / 10} MB`;
}

function downloadSelected() {
    noteLargeMedia('zip', props.slides.filter(s => selectedIds.value.has(s.id)));
    const ids = selectedTokens();
    const params = new URLSearchParams();
    if (ids) params.append('ids', ids);
    params.append('language', currentLanguageCode.value);
    if (props.entityId) params.append('entity_id', props.entityId);
    window.location.href = route('slides.download-zip') + (params.toString() ? `?${params.toString()}` : '');
}

function downloadAll() {
    noteLargeMedia('zip', props.slides);
    const params = new URLSearchParams();
    params.append('language', currentLanguageCode.value);
    if (props.showToken) params.append('show', props.showToken);
    if (props.promoToken) params.append('promo', props.promoToken);
    if (props.entityId) params.append('entity_id', props.entityId);
    window.location.href = route('slides.download-zip') + (params.toString() ? `?${params.toString()}` : '');
}

function downloadPowerPointSelected() {
    const ids = selectedTokens();
    const params = new URLSearchParams();
    if (ids) params.append('ids', ids);
    params.append('language', currentLanguageCode.value);
    if (props.entityId) params.append('entity_id', props.entityId);
    window.location.href = route('slides.download-pptx') + (params.toString() ? `?${params.toString()}` : '');
}

function downloadPowerPointAll() {
    const params = new URLSearchParams();
    params.append('language', currentLanguageCode.value);
    if (props.showToken) params.append('show', props.showToken);
    if (props.promoToken) params.append('promo', props.promoToken);
    if (props.entityId) params.append('entity_id', props.entityId);
    window.location.href = route('slides.download-pptx') + (params.toString() ? `?${params.toString()}` : '');
}

// First .revel download per browser and user: point at the app that opens it.
const showRevelationInfo = ref(false);

function startRevelationDownload(url) {
    window.location.href = url;

    const key = `revelationInfoSeen:${usePage().props.auth?.user?.id ?? 'guest'}`;
    try {
        if (localStorage.getItem(key)) return;
        localStorage.setItem(key, '1');
    } catch {
        return; // storage blocked: skip rather than nag on every download
    }
    showRevelationInfo.value = true;
}

function downloadRevelationSelected() {
    noteLargeMedia('revel', props.slides.filter(s => selectedIds.value.has(s.id)));
    const ids = selectedTokens();
    const params = new URLSearchParams();
    if (ids) params.append('ids', ids);
    params.append('language', currentLanguageCode.value);
    if (props.entityId) params.append('entity_id', props.entityId);
    startRevelationDownload(route('slides.download-revelation') + `?${params.toString()}`);
}

function downloadRevelationAll() {
    noteLargeMedia('revel', props.slides);
    const params = new URLSearchParams();
    params.append('language', currentLanguageCode.value);
    if (props.showToken) params.append('show', props.showToken);
    if (props.promoToken) params.append('promo', props.promoToken);
    if (props.entityId) params.append('entity_id', props.entityId);
    startRevelationDownload(route('slides.download-revelation') + `?${params.toString()}`);
}

// Slideshow
const showSlideshow = ref(false);
const slideshowSlides = ref([]);

// With a background video (uploaded or YouTube) in the show's frame, slides
// that are themselves videos are skipped, so two videos never play at once.
const frameHasVideo = computed(() => !!props.frame && (!!props.frame.youtube_url || !!props.frame.channel || !!props.frame.mime_type?.startsWith('video/')));
const playable = (list) => list.filter(s => (s.file_url || s.overlay_url)
    && !(frameHasVideo.value && s.mime_type?.startsWith('video/')));

function openSlideshowSelected() {
    slideshowSlides.value = playable(props.slides.filter(s => selectedIds.value.has(s.id)));
    showSlideshow.value = true;
}

function openSlideshowAll() {
    slideshowSlides.value = playable(props.slides);
    showSlideshow.value = true;
}

const { lightboxSlide, openLightbox: openLightboxRaw, closeLightbox: closeLightboxRaw } = useLightbox({
    onEscape: () => closeLightbox(),
});

// Give every slide a canonical, shareable URL: opening/closing the lightbox
// pushes/pops history entries (no Inertia visit, no reload) so the address
// bar always reflects the open slide, and the back/forward buttons work.
// backgroundUrl remembers the (language/show-filtered) URL to return to on
// close, since the lightbox URL itself carries no query string.
let backgroundUrl = null;

// A tile click always starts the lightbox in windowed mode; only landing on
// a slide's canonical URL directly starts it full-page (set true just below).
const lightboxStartExpanded = ref(false);

function openLightbox(slide) {
    lightboxStartExpanded.value = false;
    openLightboxRaw(slide);
    const slideUrl = route('slides.show', slide.token, false);
    if (window.location.pathname !== slideUrl) {
        backgroundUrl ??= window.location.pathname + window.location.search;
        window.history.pushState({ slideId: slide.id }, '', route('slides.show', slide.token));
    }
}

function closeLightbox() {
    closeLightboxRaw();
    // Match on the path rather than a pushed-state marker, so this also
    // covers landing directly on a slide's canonical URL (initialSlide),
    // whose history entry is Inertia's and carries no slideId.
    if (/^\/slides\/[a-z0-9-]+$/.test(window.location.pathname)) {
        window.history.pushState({}, '', backgroundUrl ?? (route('slides.index') + window.location.search));
        backgroundUrl = null;
    }
}

function onPopState() {
    const match = window.location.pathname.match(/^\/slides\/([a-z0-9-]+)$/);
    const slide = match ? props.slides.find(s => s.token === match[1]) : null;
    if (slide) {
        lightboxStartExpanded.value = false;
        openLightboxRaw(slide);
    } else {
        closeLightboxRaw();
    }
}

onMounted(() => {
    window.addEventListener('popstate', onPopState);
    if (props.initialSlide) {
        lightboxStartExpanded.value = true;
        openLightboxRaw(props.initialSlide);
    }
});
onUnmounted(() => window.removeEventListener('popstate', onPopState));
</script>

<template>
    <PublicLayout>
        <head><title>{{ $t('slides.page_title') }}</title></head>

        <div class="mb-8 flex flex-col sm:flex-row sm:items-end justify-between gap-4">
            <div>
                <h1 class="text-2xl font-bold text-gray-900">{{ $t('slides.announcement_slides_title') }}</h1>
            </div>

            <div class="flex flex-col sm:flex-row flex-wrap gap-3 items-start sm:items-center">
                <select :value="currentLanguageCode" @change="changeLanguage($event.target.value)"
                    class="rounded-lg border border-gray-300 px-3 py-2 pr-8 text-sm shadow-sm focus:border-indigo-500 focus:ring-indigo-500 appearance-none bg-white bg-no-repeat bg-right">
                    <option v-for="lang in languages" :key="lang.abbreviation" :value="lang.abbreviation">
                        {{ lang.name }} ({{ lang.native_name }})
                    </option>
                </select>

                <select v-if="availableShows.length > 1" :value="selectedShowKey" @change="changeShow($event.target.value)"
                    class="rounded-lg border border-gray-300 px-3 py-2 pr-8 text-sm shadow-sm focus:border-indigo-500 focus:ring-indigo-500 appearance-none bg-white bg-no-repeat bg-right">
                    <template v-for="entry in groupedShows" :key="entry.folder ? `f:${entry.folder}` : showKey(entry.show)">
                        <optgroup v-if="entry.folder" :label="entry.folder">
                            <option v-for="item in entry.items" :key="showKey(item.show)" :value="showKey(item.show)">{{ item.label }}</option>
                        </optgroup>
                        <option v-else :value="showKey(entry.show)">{{ showLabel(entry.show) }}</option>
                    </template>
                </select>

                <div class="flex flex-wrap gap-2">
                <template v-if="hasSelection">
                    <button @click="clearSelection"
                        class="rounded-lg border border-gray-300 px-4 py-2 text-sm font-medium text-gray-700 hover:bg-gray-50 transition-colors">
                        {{ $t('slides.clear') }} ({{ selectedIds.size }})
                    </button>
                    <div class="flex items-center">
                        <button @click="openSlideshowSelected"
                            class="h-9 rounded-s-lg bg-indigo-600 px-4 text-sm font-medium text-white hover:bg-indigo-700 transition-colors">
                            {{ $t('slides.slideshow') }} ({{ selectedIds.size }})
                        </button>
                        <Dropdown align="right" width="48" contentClasses="py-1 bg-white">
                            <template #trigger>
                                <button :aria-label="$t('slides.more_options')"
                                    class="flex h-9 items-center rounded-e-lg border-s border-indigo-500 bg-indigo-600 px-2 text-white hover:bg-indigo-700 transition-colors">
                                    <svg class="h-5 w-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2">
                                        <path stroke-linecap="round" stroke-linejoin="round" d="M19 9l-7 7-7-7" />
                                    </svg>
                                </button>
                            </template>
                            <template #content>
                                <a @click="downloadSelected"
                                    class="block w-full px-4 py-2 text-start text-sm leading-5 text-gray-700 transition duration-150 ease-in-out hover:bg-gray-100 focus:bg-gray-100 focus:outline-none cursor-pointer">
                                    {{ $t('slides.image_download') }}
                                </a>
                                <a @click="downloadPowerPointSelected"
                                    class="block w-full px-4 py-2 text-start text-sm leading-5 text-gray-700 transition duration-150 ease-in-out hover:bg-gray-100 focus:bg-gray-100 focus:outline-none cursor-pointer">
                                    {{ $t('slides.powerpoint_download') }}
                                </a>
                                <a @click="downloadRevelationSelected"
                                    class="block w-full px-4 py-2 text-start text-sm leading-5 text-gray-700 transition duration-150 ease-in-out hover:bg-gray-100 focus:bg-gray-100 focus:outline-none cursor-pointer">
                                    {{ $t('slides.revelation_download') }}
                                </a>
                            </template>
                        </Dropdown>
                    </div>
                </template>
                <template v-else>
                    <button @click="selectAll"
                        class="rounded-lg border border-gray-300 px-4 py-2 text-sm font-medium text-gray-700 hover:bg-gray-50 transition-colors">
                        {{ $t('slides.select_all') }}
                    </button>
                    <div v-if="slides.length" class="flex items-center">
                        <button @click="openSlideshowAll"
                            class="h-9 rounded-s-lg bg-indigo-600 px-4 text-sm font-medium text-white hover:bg-indigo-700 transition-colors">
                            {{ $t('slides.slideshow') }}
                        </button>
                        <Dropdown align="right" width="48" contentClasses="py-1 bg-white">
                            <template #trigger>
                                <button :aria-label="$t('slides.more_options')"
                                    class="flex h-9 items-center rounded-e-lg border-s border-indigo-500 bg-indigo-600 px-2 text-white hover:bg-indigo-700 transition-colors">
                                    <svg class="h-5 w-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2">
                                        <path stroke-linecap="round" stroke-linejoin="round" d="M19 9l-7 7-7-7" />
                                    </svg>
                                </button>
                            </template>
                            <template #content>
                                <a @click="downloadAll"
                                    class="block w-full px-4 py-2 text-start text-sm leading-5 text-gray-700 transition duration-150 ease-in-out hover:bg-gray-100 focus:bg-gray-100 focus:outline-none cursor-pointer">
                                    {{ $t('slides.image_download') }}
                                </a>
                                <a @click="downloadPowerPointAll"
                                    class="block w-full px-4 py-2 text-start text-sm leading-5 text-gray-700 transition duration-150 ease-in-out hover:bg-gray-100 focus:bg-gray-100 focus:outline-none cursor-pointer">
                                    {{ $t('slides.powerpoint_download') }}
                                </a>
                                <a @click="downloadRevelationAll"
                                    class="block w-full px-4 py-2 text-start text-sm leading-5 text-gray-700 transition duration-150 ease-in-out hover:bg-gray-100 focus:bg-gray-100 focus:outline-none cursor-pointer">
                                    {{ $t('slides.revelation_download') }}
                                </a>
                            </template>
                        </Dropdown>
                    </div>
                </template>
                </div>
            </div>
        </div>

        <div v-if="largeMedia.kind" role="status"
            class="mb-4 flex items-start gap-3 rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">
            <svg class="mt-0.5 h-5 w-5 flex-none text-amber-500" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2" aria-hidden="true">
                <path stroke-linecap="round" stroke-linejoin="round" d="M12 9v3.75m0 3.75h.008v.008H12v-.008zM10.29 3.86L1.82 18a2 2 0 001.71 3h16.94a2 2 0 001.71-3L13.71 3.86a2 2 0 00-3.42 0z" />
            </svg>
            <div class="flex-1">
                <p class="font-medium">{{ $t(`slides.${largeMedia.kind}_large_media`, { count: largeMedia.slides.length, size: formatMegabytes(largeMedia.max) }, largeMedia.slides.length) }}</p>
                <p class="mt-1">{{ largeMedia.slides.map(s => s.title).join(', ') }}</p>
                <p class="mt-1 text-amber-800">{{ $t(`slides.${largeMedia.kind}_large_media_hint`) }}</p>
            </div>
            <button type="button" @click="largeMedia = { kind: null, slides: [], max: 0 }" :aria-label="$t('slides.dismiss')"
                class="flex-none rounded p-1 text-amber-700 hover:bg-amber-100">
                <svg class="h-4 w-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2" aria-hidden="true">
                    <path stroke-linecap="round" stroke-linejoin="round" d="M6 18L18 6M6 6l12 12" />
                </svg>
            </button>
        </div>

        <!-- Grid -->
        <div v-if="slides.length" class="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5">
            <SlideCard
                v-for="slide in slides"
                :key="slide.id"
                :slide="slide"
                :selectable="true"
                :selected="selectedIds.has(slide.id)"
                :show-expiry="false"
                :show-validation-warning="false"
                @toggle-select="toggleSelect"
                @open="openLightbox"
            />
        </div>

        <div v-else class="mt-16 text-center">
            <svg class="mx-auto h-16 w-16 text-gray-200" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="1.5"
                    d="M9.75 17L9 20l-1 1h8l-1-1-.75-3M3 13h18M5 17h14a2 2 0 002-2V5a2 2 0 00-2-2H5a2 2 0 00-2 2v10a2 2 0 002 2z" />
            </svg>
            <p class="mt-4 text-lg font-medium text-gray-500">{{ $t('slides.no_slides_available') }}</p>
            <p class="text-sm text-gray-400">{{ $t('slides.check_back_soon') }}</p>
        </div>
        <!-- Slideshow Modal -->
        <SlideshowModal :show="showSlideshow" :slides="slideshowSlides" :frame="frame" :menu="playMode === 'menu'" :menu-title="playTitle || ''" :interval-seconds="delaySeconds" @close="showSlideshow = false" />
        <RevelationInfoModal :show="showRevelationInfo" @close="showRevelationInfo = false" />

        <SlideLightbox :slide="lightboxSlide" :start-expanded="lightboxStartExpanded" @close="closeLightbox" />
    </PublicLayout>
</template>
