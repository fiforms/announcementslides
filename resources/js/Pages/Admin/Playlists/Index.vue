<script setup>
import { ref } from 'vue';
import { Link, router } from '@inertiajs/vue3';
import AdminLayout from '@/Layouts/AdminLayout.vue';

const props = defineProps({
    promos: { type: Array, default: () => [] },
});

// ── Rename ──────────────────────────────────────────────────────────────────

const renamingId = ref(null);
const renameValue = ref('');

function startRename(promo) {
    renamingId.value = promo.id;
    renameValue.value = promo.name;
}

function saveRename(promo) {
    const name = renameValue.value.trim();
    if (!name || name === promo.name) {
        renamingId.value = null;
        return;
    }
    router.patch(route('admin.playlists.update', promo.id), { name }, {
        preserveScroll: true,
        onSuccess: () => { renamingId.value = null; },
    });
}

// ── Remove / delete ─────────────────────────────────────────────────────────

function detachSlide(promo, slide) {
    if (confirm(`Remove "${slide.title}" from "${promo.name}" at every site? The slide itself is kept.`)) {
        router.delete(route('admin.playlists.slides.detach', [promo.id, slide.id]), { preserveScroll: true });
    }
}

function moveSlide(promo, slide, targetId) {
    const target = props.promos.find(p => p.id === Number(targetId));
    if (!target) return;
    if (confirm(`Move "${slide.title}" from "${promo.name}" to "${target.name}" at every site?`)) {
        router.post(route('admin.playlists.slides.move', [promo.id, slide.id]), { target_id: target.id }, { preserveScroll: true });
    }
}

function setPlayMode(promo, play_mode) {
    router.patch(route('admin.playlists.update', promo.id), { play_mode }, { preserveScroll: true });
}

function setDelay(promo, event) {
    const delay_seconds = Math.round(Number(event.target.value));
    if (!Number.isFinite(delay_seconds) || delay_seconds < 1) {
        event.target.value = promo.delay_seconds;
        return;
    }
    router.patch(route('admin.playlists.update', promo.id), { delay_seconds }, { preserveScroll: true });
}

function destroy(promo) {
    if (confirm(`Delete "${promo.name}" from all ${promo.sites_count} site(s)? Its slides are kept.`)) {
        router.delete(route('admin.playlists.destroy', promo.id), { preserveScroll: true });
    }
}

// ── Links ───────────────────────────────────────────────────────────────────

const copiedUrl = ref(null);

async function copyLink(url) {
    try {
        await navigator.clipboard.writeText(url);
        copiedUrl.value = url;
        setTimeout(() => { if (copiedUrl.value === url) copiedUrl.value = null; }, 2000);
    } catch {
        window.prompt('Copy this link:', url);
    }
}

function formatDate(iso) {
    return iso ? new Date(iso).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' }) : null;
}

function slideState(slide) {
    if (slide.is_current) return { label: 'Live', classes: 'bg-green-100 text-green-700' };
    if (slide.status !== 'published') return { label: slide.status, classes: 'bg-gray-100 text-gray-600' };
    if (slide.expires_at && new Date(slide.expires_at) <= new Date()) return { label: 'Expired', classes: 'bg-red-100 text-red-700' };
    return { label: 'Upcoming', classes: 'bg-amber-100 text-amber-700' };
}
</script>

<template>
    <AdminLayout>
        <template #header>
            <h1 class="text-xl font-semibold text-gray-900">Playlists</h1>
        </template>

        <p class="mb-6 max-w-3xl text-sm text-gray-500">
            Playlists are separate shows distributed to every site (e.g. a special promo video, or a weekly series).
            Add slides to one with its <em>Upload content</em> button, or create a new one from
            <Link :href="route('admin.slides.index')" class="text-indigo-600 hover:underline">Slides</Link>
            by choosing <em>Add to a separate playlist</em> when uploading. A playlist is removed from every
            site automatically once none of its slides are live.
        </p>

        <div v-if="promos.length" class="space-y-6">
            <div v-for="promo in promos" :key="promo.id" class="rounded-xl border border-gray-200 bg-white shadow-sm">
                <div class="flex flex-wrap items-start justify-between gap-4 border-b border-gray-100 px-5 py-4">
                    <div class="min-w-0">
                        <form v-if="renamingId === promo.id" class="flex items-center gap-2" @submit.prevent="saveRename(promo)">
                            <input v-model="renameValue" type="text" autofocus
                                class="rounded-lg border-gray-300 text-sm shadow-sm focus:border-indigo-500 focus:ring-indigo-500" />
                            <button type="submit"
                                class="rounded-md bg-indigo-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-indigo-700">Save</button>
                            <button type="button" @click="renamingId = null"
                                class="rounded-md border border-gray-300 px-2.5 py-1 text-xs font-medium text-gray-700 hover:bg-gray-50">Cancel</button>
                        </form>
                        <h2 v-else class="text-base font-semibold text-gray-900">{{ promo.name }}</h2>
                        <p class="mt-1 text-xs text-gray-500">
                            On {{ promo.sites_count }} site(s)
                            <template v-if="promo.creator"> · created by {{ promo.creator.name }}</template>
                            · {{ formatDate(promo.created_at) }}
                        </p>
                    </div>

                    <div class="flex flex-wrap items-center gap-2">
                        <label class="flex items-center gap-1.5 text-xs text-gray-600"
                            title="Menu: viewers pick a slide from a grid; it plays once, then Back returns to the grid (e.g. a weekly video series). Sequence: slides play in order and loop.">
                            Plays as
                            <select :value="promo.play_mode" @change="setPlayMode(promo, $event.target.value)"
                                class="rounded-md border-gray-300 py-1 pl-2 pr-7 text-xs shadow-sm focus:border-indigo-500 focus:ring-indigo-500">
                                <option value="sequence">Sequence</option>
                                <option value="menu">Menu (pick one)</option>
                            </select>
                        </label>
                        <label class="flex items-center gap-1.5 text-xs text-gray-600"
                            title="Seconds each slide stays on screen. Churches that haven't set their own pace for their copy follow this.">
                            Seconds per slide
                            <input type="number" min="1" max="3600" step="1" :value="promo.delay_seconds" :key="promo.id + '-' + promo.delay_seconds"
                                @change="setDelay(promo, $event)"
                                class="w-20 rounded-md border-gray-300 py-1 px-2 text-xs shadow-sm focus:border-indigo-500 focus:ring-indigo-500" />
                        </label>
                        <Link :href="route('admin.playlists.upload', promo.id)"
                            class="rounded-md bg-indigo-600 px-2.5 py-1 text-xs font-medium text-white hover:bg-indigo-700 transition-colors">
                            Upload content
                        </Link>
                        <a :href="promo.public_url" target="_blank" rel="noopener"
                            class="rounded-md border border-gray-300 px-2.5 py-1 text-xs font-medium text-gray-700 hover:bg-gray-50 transition-colors">
                            View
                        </a>
                        <button type="button" @click="copyLink(promo.public_url)"
                            class="rounded-md border border-gray-300 px-2.5 py-1 text-xs font-medium text-gray-700 hover:bg-gray-50 transition-colors">
                            {{ copiedUrl === promo.public_url ? 'Copied!' : 'Copy link' }}
                        </button>
                        <button v-if="renamingId !== promo.id" type="button" @click="startRename(promo)"
                            class="rounded-md border border-gray-300 px-2.5 py-1 text-xs font-medium text-gray-700 hover:bg-gray-50 transition-colors">
                            Rename
                        </button>
                        <button type="button" @click="destroy(promo)"
                            class="rounded-md border border-red-200 px-2.5 py-1 text-xs font-medium text-red-600 hover:bg-red-50 transition-colors">
                            Delete
                        </button>
                    </div>
                </div>

                <ul v-if="promo.slides.length" class="divide-y divide-gray-100">
                    <li v-for="slide in promo.slides" :key="slide.id" class="flex flex-wrap items-center gap-4 px-5 py-3">
                        <div class="h-12 w-20 flex-shrink-0 overflow-hidden rounded bg-slate-100">
                            <img v-if="slide.thumbnail_url || (slide.file_url && !slide.mime_type?.startsWith('video/'))"
                                :src="slide.thumbnail_url || slide.file_url" class="h-full w-full object-cover" />
                        </div>
                        <div class="min-w-0 flex-1">
                            <div class="flex items-center gap-2">
                                <span class="truncate text-sm font-medium text-gray-900">{{ slide.title }}</span>
                                <span class="rounded-full px-2 py-0.5 text-xs font-semibold capitalize" :class="slideState(slide).classes">
                                    {{ slideState(slide).label }}
                                </span>
                            </div>
                            <p class="mt-0.5 text-xs text-gray-500">
                                <template v-if="slide.publish_at">From {{ formatDate(slide.publish_at) }} · </template>
                                {{ slide.expires_at ? `Expires ${formatDate(slide.expires_at)}` : 'No expiry' }}
                            </p>
                        </div>
                        <div class="flex flex-wrap items-center gap-2">
                            <button type="button" @click="copyLink(slide.public_url)"
                                class="rounded-md border border-gray-300 px-2.5 py-1 text-xs font-medium text-gray-700 hover:bg-gray-50 transition-colors">
                                {{ copiedUrl === slide.public_url ? 'Copied!' : 'Copy link' }}
                            </button>
                            <Link :href="route('admin.slides.edit', { slide: slide.id, from: 'playlists' })"
                                class="rounded-md border border-gray-300 px-2.5 py-1 text-xs font-medium text-gray-700 hover:bg-gray-50 transition-colors">
                                Edit
                            </Link>
                            <select v-if="promos.length > 1" value="" aria-label="Move to playlist"
                                @change="moveSlide(promo, slide, $event.target.value); $event.target.value = ''"
                                class="rounded-md border-gray-300 py-1 pl-2 pr-7 text-xs shadow-sm focus:border-indigo-500 focus:ring-indigo-500">
                                <option value="" disabled>Move to playlist…</option>
                                <option v-for="other in promos.filter(p => p.id !== promo.id)" :key="other.id" :value="other.id">{{ other.name }}</option>
                            </select>
                            <button type="button" @click="detachSlide(promo, slide)"
                                class="rounded-md border border-red-200 px-2.5 py-1 text-xs font-medium text-red-600 hover:bg-red-50 transition-colors">
                                Remove
                            </button>
                        </div>
                    </li>
                </ul>
                <p v-else class="px-5 py-4 text-sm text-gray-400">No slides — this promo will be swept automatically.</p>
            </div>
        </div>

        <div v-else class="rounded-xl border-2 border-dashed border-gray-200 py-16 text-center">
            <p class="text-gray-400">No playlists yet.</p>
        </div>
    </AdminLayout>
</template>
