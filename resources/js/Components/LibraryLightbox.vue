<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { router } from '@inertiajs/vue3';
import { useI18n } from 'vue-i18n';

// Admin → Library viewer: plays a background (video or image) or shows a
// template, with its description and metadata underneath. The pencil toggles
// the write operations (rename, description, sound, delete, edit overlay).
const props = defineProps({
    item: { type: Object, default: null },
});
const emit = defineEmits(['close']);

const { t } = useI18n();

const editing = ref(false);
const title = ref('');
const description = ref('');
const saving = ref(false);

watch(() => props.item?.id, () => {
    editing.value = false;
    resetFields();
}, { immediate: true });

function resetFields() {
    title.value = props.item?.title ?? '';
    description.value = props.item?.description ?? '';
}

const isTemplate = computed(() => props.item?.kind === 'template');
const dirty = computed(() => title.value.trim() !== props.item?.title
    || (description.value.trim() || null) !== (props.item?.description || null));

function bytes(n) {
    if (!n) return null;
    if (n >= 1048576) return `${(n / 1048576).toFixed(1)} MB`;
    return `${Math.max(1, Math.round(n / 1024))} KB`;
}
function duration(s) {
    if (!s && s !== 0) return null;
    return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

const meta = computed(() => {
    const i = props.item;
    if (!i) return [];
    const rows = [];
    if (i.image_width && i.image_height) rows.push([t('library.meta_dimensions'), `${i.image_width} × ${i.image_height}`]);
    if (i.is_video && duration(i.duration_seconds)) rows.push([t('library.meta_duration'), duration(i.duration_seconds)]);
    if (i.is_video) rows.push([t('library.meta_audio'), i.has_sound ? t('library.sound') : t('library.meta_silent')]);
    if (bytes(i.file_size)) rows.push([t('library.meta_size'), bytes(i.file_size)]);
    if (i.mime_type && !isTemplate.value) rows.push([t('library.meta_type'), i.mime_type]);
    if (i.original_filename && !isTemplate.value) rows.push([t('library.meta_filename'), i.original_filename]);
    if (!isTemplate.value) rows.push([t('library.meta_used'), t('library.used_by', { n: i.uses })]);
    if (i.created_at) rows.push([t('library.meta_added'), new Date(i.created_at).toLocaleDateString()]);
    return rows;
});

function patch(data, onSuccess) {
    saving.value = true;
    router.patch(route('admin.library.update', props.item.id), data, {
        preserveScroll: true,
        preserveState: true,
        onSuccess,
        onFinish: () => { saving.value = false; },
    });
}

function save() {
    if (!title.value.trim()) return;
    patch({ title: title.value.trim(), description: description.value.trim() || null }, () => { editing.value = false; });
}
function toggleSound() {
    patch({ has_sound: !props.item.has_sound });
}
function remove() {
    const key = isTemplate.value ? 'library.delete_template_confirm' : 'library.delete_background_confirm';
    if (!confirm(t(key, { title: props.item.title }))) return;
    router.delete(route('admin.library.destroy', props.item.id), {
        preserveScroll: true,
        onSuccess: () => emit('close'),
    });
}

function onKey(e) {
    if (e.key === 'Escape' && props.item) {
        if (editing.value) { editing.value = false; resetFields(); } else emit('close');
    }
}
onMounted(() => window.addEventListener('keydown', onKey));
onBeforeUnmount(() => window.removeEventListener('keydown', onKey));

const btn = 'rounded-lg border border-gray-300 px-3 py-1.5 text-sm font-medium text-gray-700 hover:bg-gray-50 disabled:opacity-50';
</script>

<template>
    <Teleport to="body">
        <div v-if="item" class="fixed inset-0 z-50 flex items-center justify-center overflow-y-auto bg-black/85 p-4"
            role="dialog" aria-modal="true" :aria-label="item.title" @click.self="$emit('close')">
            <button type="button" class="absolute right-4 top-4 z-10 rounded-full bg-white/10 p-2 text-white hover:bg-white/20"
                :aria-label="$t('library.close')" @click="$emit('close')">
                <svg class="h-6 w-6" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2"><path stroke-linecap="round" stroke-linejoin="round" d="M6 18L18 6M6 6l12 12" /></svg>
            </button>

            <div class="w-full max-w-4xl overflow-hidden rounded-xl bg-white shadow-2xl">
                <!-- Media -->
                <div class="flex justify-center bg-black"
                    :class="isTemplate ? 'bg-slate-700' : ''">
                    <video v-if="item.is_video" :key="item.id" :src="item.file_url" :poster="item.thumbnail_url" controls autoplay loop playsinline
                        class="max-h-[60vh] w-full bg-black" />
                    <img v-else-if="!isTemplate && item.file_url" :src="item.file_url" :alt="item.title" class="max-h-[60vh] w-full object-contain" />
                    <div v-else-if="isTemplate" class="aspect-video max-h-[60vh] w-full bg-[linear-gradient(45deg,#64748b_25%,transparent_25%,transparent_75%,#64748b_75%),linear-gradient(45deg,#64748b_25%,transparent_25%,transparent_75%,#64748b_75%)] bg-[length:16px_16px] bg-[position:0_0,8px_8px]">
                        <img v-if="item.ready" :src="item.preview_url" :alt="item.title" class="h-full w-full object-contain" />
                        <div v-else class="flex h-full items-center justify-center px-3 text-center text-sm text-slate-200">{{ $t('library.template_empty') }}</div>
                    </div>
                    <div v-else class="flex aspect-video items-center justify-center text-sm text-gray-400">{{ $t('library.processing') }}</div>
                </div>

                <!-- Details -->
                <div class="space-y-4 p-5">
                    <template v-if="!editing">
                        <div class="flex items-start justify-between gap-3">
                            <h2 class="text-lg font-semibold text-gray-900">{{ item.title }}</h2>
                            <button type="button" class="shrink-0 rounded-full p-2 text-gray-500 hover:bg-gray-100 hover:text-indigo-700"
                                :title="$t('library.edit')" :aria-label="$t('library.edit')" @click="editing = true">
                                <svg class="h-5 w-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" stroke-width="2"><path stroke-linecap="round" stroke-linejoin="round" d="M16.862 4.487l1.687-1.688a1.875 1.875 0 112.652 2.652L10.582 16.07a4.5 4.5 0 01-1.897 1.13L6 18l.8-2.685a4.5 4.5 0 011.13-1.897l8.932-8.931zm0 0L19.5 7.125" /></svg>
                            </button>
                        </div>
                        <p v-if="item.description" class="whitespace-pre-line text-sm text-gray-700">{{ item.description }}</p>
                        <p v-else class="text-sm italic text-gray-400">{{ $t('library.no_description') }}</p>
                    </template>

                    <!-- Write operations -->
                    <form v-else class="space-y-4 rounded-lg border border-indigo-100 bg-indigo-50/40 p-4" @submit.prevent="save">
                        <label class="block text-sm font-medium text-gray-700">
                            {{ $t('library.name') }}
                            <input v-model="title" type="text" required maxlength="255" autofocus
                                class="mt-1 block w-full rounded-lg border-gray-300 text-sm shadow-sm focus:border-indigo-500 focus:ring-indigo-500" />
                        </label>
                        <label class="block text-sm font-medium text-gray-700">
                            {{ $t('library.description') }}
                            <textarea v-model="description" rows="3" maxlength="2000"
                                class="mt-1 block w-full rounded-lg border-gray-300 text-sm shadow-sm focus:border-indigo-500 focus:ring-indigo-500" />
                        </label>
                        <div class="flex flex-wrap items-center gap-2">
                            <button type="submit" :disabled="saving || !dirty || !title.trim()"
                                class="rounded-lg bg-indigo-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50">{{ $t('library.save') }}</button>
                            <button type="button" :class="btn" @click="editing = false; resetFields()">{{ $t('library.cancel') }}</button>
                            <span class="mx-1 hidden h-5 border-l border-gray-300 sm:block" />
                            <button v-if="item.is_video" type="button" :class="btn" :disabled="saving" @click="toggleSound">
                                {{ item.has_sound ? $t('library.make_silent') : $t('library.has_sound') }}
                            </button>
                            <a v-if="isTemplate" :href="route('admin.library.templates.edit', item.id)" :class="btn">{{ $t('library.edit_template') }}</a>
                            <button type="button" class="ml-auto rounded-lg border border-red-200 px-3 py-1.5 text-sm font-medium text-red-600 hover:bg-red-50" @click="remove">{{ $t('library.delete') }}</button>
                        </div>
                    </form>

                    <dl v-if="meta.length" class="grid grid-cols-2 gap-x-6 gap-y-2 border-t border-gray-100 pt-4 text-sm sm:grid-cols-3">
                        <div v-for="[label, value] in meta" :key="label" class="min-w-0">
                            <dt class="text-xs uppercase tracking-wide text-gray-400">{{ label }}</dt>
                            <dd class="truncate text-gray-800" :title="value">{{ value }}</dd>
                        </div>
                    </dl>
                </div>
            </div>
        </div>
    </Teleport>
</template>
