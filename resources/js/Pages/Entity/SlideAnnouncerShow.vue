<script setup>
import HelpLink from '@/Components/HelpLink.vue';
import { ref, computed, watch } from 'vue';
import { useForm, router, Link } from '@inertiajs/vue3';
import { useI18n } from 'vue-i18n';
import QRCode from 'qrcode';
import AuthenticatedLayout from '@/Layouts/AuthenticatedLayout.vue';

const { t, locale } = useI18n();

const props = defineProps({
    entity: { type: Object, required: true },
    device: { type: Object, required: true },
    heartbeats: { type: Array, default: () => [] },
    languages: { type: Array, default: () => [] },
});

// interval_seconds also lives in the same `settings` JSON blob the raw
// textarea edits (Slideshow.vue's DEFAULT_INTERVAL_SECONDS is 10) — pulled
// out into its own field since "how fast do slides switch" is common enough
// to deserve a real control instead of hand-editing JSON. settings_pin is
// the on-device Settings PIN gate (4-6 digits, optional) — same treatment.
// stream_timeout_hours: the kiosk stops a live channel / YouTube background
// after this long with no remote activity (Slideshow.vue; default 5, 0 = never).
const { interval_seconds, settings_pin, stream_timeout_hours, ...otherSettings } = props.device.settings ?? {};

// LAN Video Receiver settings, as last reported by the device (or a web
// edit it hasn't applied yet) — synced both ways by revision, see
// App\Support\SlideAnnouncerVideoReceiver. Null until the device runs an
// app version that reports them.
const receiver = props.device.srt_sink_config ?? {};

const form = useForm({
    name: props.device.name,
    language_id: props.device.language_id ?? '',
    update_channel: props.device.update_channel,
    auto_update_enabled: props.device.auto_update_enabled,
    rx_enabled: receiver.enabled ?? receiver.local_enabled ?? false,
    rx_mode: receiver.mode ?? 'srt',
    rx_passphrase_required: receiver.passphrase_required ?? true,
    rx_passphrase: receiver.passphrase || props.device.srt_sink_passphrase || '',
    rx_multicast_group: receiver.multicast_group || '',
    rx_multicast_port: receiver.multicast_port ?? 5000,
    rx_multicast_passphrase: receiver.multicast_passphrase || '',
    rx_sender_host: receiver.sender_host || '',
    rx_sender_port: receiver.sender_port ?? 5000,
    rx_sender_passphrase: receiver.sender_passphrase || '',
    rx_srt_latency_ms: receiver.srt_latency_ms ?? 120,
    rx_rist_buffer_ms: receiver.rist_buffer_ms ?? 500,
    rx_encryption_bits: receiver.rist_encryption_bits ?? 128,
    interval_seconds: interval_seconds ?? 10,
    stream_timeout_hours: stream_timeout_hours ?? 5,
    settings_pin: settings_pin ?? '',
    settings_text: JSON.stringify(otherSettings, null, 2),
});

const settingsError = ref('');

const jsonValid = computed(() => {
    try {
        JSON.parse(form.settings_text || '{}');
        return true;
    } catch {
        return false;
    }
});

const pinValid = computed(() => /^\d{4,6}$/.test(form.settings_pin) || form.settings_pin === '');

// Same rule as the server and the device (10-79 printable ASCII characters,
// no spaces). Blank is left to the server (optional except where a mode
// needs one). Only the field shown for the current mode is checked.
function passphraseProblem(value) {
    if (!value) return null;
    if (value.length < 10 || value.length > 79) return t('slide_announcers.passphrase_length', { count: value.length });
    if (/\s/.test(value)) return t('slide_announcers.passphrase_space');
    if (!/^[\x21-\x7E]+$/.test(value)) return t('slide_announcers.passphrase_chars');
    return null;
}
// SRT mode with the password switched off: nothing to validate or show.
const isOpenSrt = computed(() => form.rx_mode === 'srt' && !form.rx_passphrase_required);
const passphraseError = computed(() => {
    if (isOpenSrt.value) return null;
    if (isMulticast.value) return passphraseProblem(form.rx_multicast_passphrase);
    if (isCaller.value) return passphraseProblem(form.rx_sender_passphrase);
    return passphraseProblem(form.rx_passphrase);
});

function submit() {
    settingsError.value = '';
    if (passphraseError.value) return;
    let settings;
    try {
        settings = JSON.parse(form.settings_text || '{}');
    } catch (e) {
        settingsError.value = t('slide_announcers.json_error', { message: e.message });
        return;
    }
    if (!pinValid.value) {
        settingsError.value = t('slide_announcers.pin_error');
        return;
    }

    form.transform((data) => ({
        name: data.name,
        language_id: data.language_id || null,
        update_channel: data.update_channel,
        auto_update_enabled: data.auto_update_enabled,
        srt_sink_config: {
            enabled: !!data.rx_enabled,
            mode: data.rx_mode,
            passphrase: data.rx_passphrase || null,
            passphrase_required: !!data.rx_passphrase_required,
            multicast_group: data.rx_multicast_group || null,
            multicast_port: data.rx_multicast_port === '' ? null : Number(data.rx_multicast_port),
            multicast_passphrase: data.rx_multicast_passphrase || null,
            sender_host: data.rx_sender_host || null,
            sender_port: data.rx_sender_port === '' ? null : Number(data.rx_sender_port),
            sender_passphrase: data.rx_sender_passphrase || null,
            rist_encryption_bits: Number(data.rx_encryption_bits),
            srt_latency_ms: data.rx_srt_latency_ms === '' ? null : Number(data.rx_srt_latency_ms),
            rist_buffer_ms: data.rx_rist_buffer_ms === '' ? null : Number(data.rx_rist_buffer_ms),
        },
        settings: {
            ...settings,
            interval_seconds: Number(data.interval_seconds),
            stream_timeout_hours: Number(data.stream_timeout_hours) || 0,
            settings_pin: data.settings_pin || null,
        },
    })).patch(route('slide-announcers.update', { slideAnnouncer: props.device.id, entity_id: props.entity.id }));
}

function unpair() {
    if (confirm(t('slide_announcers.unpair_confirm', { name: props.device.name }))) {
        router.delete(route('slide-announcers.destroy', { slideAnnouncer: props.device.id, entity_id: props.entity.id }), {
            onSuccess: () => router.visit(route('slide-announcers.index', { entity_id: props.entity.id })),
        });
    }
}

function formatDate(iso) {
    return iso ? new Date(iso).toLocaleString(locale.value) : t('slide_announcers.never');
}

const isRist = computed(() => form.rx_mode !== 'srt');
const isMulticast = computed(() => form.rx_mode === 'rist_multicast');
const isCaller = computed(() => form.rx_mode === 'rist_caller');
const ristSupported = computed(() => receiver.rist_supported !== false);

// Same alphabet/length as the device's own generate_passphrase().
function generatePassphrase() {
    const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789';
    const bytes = crypto.getRandomValues(new Uint32Array(10));
    form.rx_passphrase = Array.from(bytes, (b) => alphabet[b % alphabet.length]).join('');
}

// Mirrors kiosk-products/slideannouncer/backend/srt_sink.py's sender_url(): the
// URL to configure a sender (OBS, vMix, an encoder) with. Built from the
// form's current values so it previews an unsaved change.
// Same stops as the device's Settings > SRT Sink slider (fine steps where
// tuning matters, coarse at the high end), so the slider moves over a stop
// index and maps back to ms.
const SRT_LATENCY_STOPS_MS = [60, 120, 180, 240, 300, 450, 600];
const RIST_BUFFER_STOPS_MS = [100, 200, 300, 500, 750, 1000, 1500, 2000];
const bufferStops = computed(() => (isRist.value ? RIST_BUFFER_STOPS_MS : SRT_LATENCY_STOPS_MS));
const bufferField = computed(() => (isRist.value ? 'rx_rist_buffer_ms' : 'rx_srt_latency_ms'));
const bufferIndex = computed(() => {
    const ms = Number(form[bufferField.value]);
    let best = 0;
    bufferStops.value.forEach((stop, i) => {
        if (Math.abs(stop - ms) < Math.abs(bufferStops.value[best] - ms)) best = i;
    });
    return best;
});
function setBuffer(index) {
    form[bufferField.value] = bufferStops.value[index];
}

const connectUrl = computed(() => {
    const latencyMs = Number(form.rx_srt_latency_ms) || 120;
    const bufferMs = Number(form.rx_rist_buffer_ms) || 500;
    // Caller mode: this device dials out, so the sender listens ("@" = listen)
    // on the port saved here, with the secret/encryption saved here.
    if (isCaller.value) {
        if (!form.rx_sender_passphrase || !form.rx_sender_port) return null;
        return `rist://@0.0.0.0:${form.rx_sender_port}?secret=${encodeURIComponent(form.rx_sender_passphrase)}&aes-type=${form.rx_encryption_bits}&buffer=${bufferMs}`;
    }
    if (form.rx_mode === 'srt') {
        if (!props.device.hostname) return null;
        const url = `srt://${props.device.hostname}.local:${receiver.srt_port ?? 7002}?mode=caller&latency=${latencyMs * 1000}`;
        if (isOpenSrt.value) return url;
        return form.rx_passphrase ? `${url}&passphrase=${encodeURIComponent(form.rx_passphrase)}` : null;
    }
    const [host, port, secret] = isMulticast.value
        ? [form.rx_multicast_group, form.rx_multicast_port, form.rx_multicast_passphrase]
        : [props.device.hostname && `${props.device.hostname}.local`, receiver.rist_port ?? 5000, form.rx_passphrase];
    if (!host || !secret) return null;
    return `rist://${host}:${port}?secret=${encodeURIComponent(secret)}&aes-type=${form.rx_encryption_bits}&buffer=${bufferMs}`;
});

const qrDataUrl = ref(null);
watch(connectUrl, async (url) => {
    qrDataUrl.value = url ? await QRCode.toDataURL(url, { width: 180, margin: 1 }) : null;
}, { immediate: true });

function copyConnectUrl() {
    if (connectUrl.value) navigator.clipboard?.writeText(connectUrl.value);
}
</script>

<template>
    <AuthenticatedLayout>
        <div class="mx-auto max-w-4xl px-4 py-8 sm:px-6 lg:px-8 space-y-6">
            <Link :href="route('slide-announcers.index', { entity_id: entity.id })" class="text-sm text-indigo-600 hover:text-indigo-800">
                &larr; {{ $t('slide_announcers.back_to_devices') }}
            </Link>

            <div class="flex items-center justify-between">
                <div>
                    <h1 class="text-xl font-semibold text-gray-900">{{ device.name }}</h1>
                    <p class="text-sm text-gray-500">{{ entity.name }}</p>
                </div>
                <span :class="device.online ? 'bg-green-100 text-green-800' : 'bg-gray-100 text-gray-600'"
                    class="rounded-full px-3 py-1 text-xs font-medium">
                    {{ device.online ? $t('slide_announcers.online') : $t('slide_announcers.offline') }}
                </span>
            </div>

            <!-- Device info (server-reported, read-only) -->
            <div class="rounded-xl border border-gray-200 bg-white p-6 shadow-sm">
                <h2 class="text-sm font-semibold text-gray-500 uppercase tracking-wide mb-4">{{ $t('slide_announcers.device_info') }}</h2>
                <dl class="grid grid-cols-1 sm:grid-cols-2 gap-x-6 gap-y-3 text-sm">
                    <div>
                        <dt class="text-gray-500">{{ $t('slide_announcers.app_version') }}</dt>
                        <dd class="font-medium text-gray-900">{{ device.app_version || '—' }}</dd>
                    </div>
                    <div>
                        <dt class="text-gray-500">{{ $t('slide_announcers.os_version') }}</dt>
                        <dd class="font-medium text-gray-900">{{ device.os_version || '—' }}</dd>
                    </div>
                    <div>
                        <dt class="text-gray-500">{{ $t('slide_announcers.architecture') }}</dt>
                        <dd class="font-medium text-gray-900">{{ device.architecture || '—' }}</dd>
                    </div>
                    <div>
                        <dt class="text-gray-500">{{ $t('slide_announcers.cpu_temperature') }}</dt>
                        <dd class="font-medium text-gray-900">
                            {{ device.last_cpu_temp_c != null ? `${device.last_cpu_temp_c}°C` : '—' }}
                        </dd>
                    </div>
                    <div>
                        <dt class="text-gray-500">{{ $t('slide_announcers.last_ip') }}</dt>
                        <dd class="font-medium text-gray-900">{{ device.last_ip || '—' }}</dd>
                    </div>
                    <div>
                        <dt class="text-gray-500">{{ $t('slide_announcers.mac_address') }}</dt>
                        <dd class="font-mono text-gray-900">{{ device.mac_address || '—' }}</dd>
                    </div>
                    <div>
                        <dt class="text-gray-500">{{ $t('slide_announcers.device_uuid') }}</dt>
                        <dd class="font-mono text-xs text-gray-900">{{ device.device_uuid || '—' }}</dd>
                    </div>
                    <div>
                        <dt class="text-gray-500">{{ $t('slide_announcers.last_seen') }}</dt>
                        <dd class="font-medium text-gray-900">{{ formatDate(device.last_seen_at) }}</dd>
                    </div>
                    <div>
                        <dt class="text-gray-500">{{ $t('slide_announcers.paired') }}</dt>
                        <dd class="font-medium text-gray-900">{{ formatDate(device.paired_at) }}</dd>
                    </div>
                </dl>
            </div>

            <!-- Settings (editable, pushed to the device on its next slide sync) -->
            <form @submit.prevent="submit" class="rounded-xl border border-gray-200 bg-white p-6 shadow-sm space-y-5">
                <h2 class="text-sm font-semibold text-gray-500 uppercase tracking-wide">{{ $t('slide_announcers.settings') }}</h2>

                <div>
                    <label class="block text-sm font-medium text-gray-700 mb-1">{{ $t('slide_announcers.name') }}</label>
                    <input v-model="form.name" type="text" required
                        class="w-full rounded-lg border border-gray-300 px-3 py-2 text-sm shadow-sm focus:border-indigo-500 focus:ring-indigo-500" />
                    <p v-if="form.errors.name" class="mt-1 text-xs text-red-600">{{ form.errors.name }}</p>
                </div>

                <div>
                    <label class="block text-sm font-medium text-gray-700 mb-1">{{ $t('slide_announcers.language') }}</label>
                    <select v-model="form.language_id"
                        class="w-full rounded-lg border border-gray-300 px-3 py-2 text-sm shadow-sm focus:border-indigo-500 focus:ring-indigo-500">
                        <option value="">{{ $t('slide_announcers.language_default') }}</option>
                        <option v-for="lang in languages" :key="lang.id" :value="lang.id">{{ lang.name }}</option>
                    </select>
                    <p class="mt-1 text-xs text-gray-500">
                        {{ $t('slide_announcers.language_help') }}
                    </p>
                    <p v-if="form.errors.language_id" class="mt-1 text-xs text-red-600">{{ form.errors.language_id }}</p>
                </div>

                <div class="grid grid-cols-1 sm:grid-cols-2 gap-4">
                    <div>
                        <label class="block text-sm font-medium text-gray-700 mb-1">{{ $t('slide_announcers.update_channel') }}</label>
                        <select v-model="form.update_channel"
                            class="w-full rounded-lg border border-gray-300 px-3 py-2 text-sm shadow-sm focus:border-indigo-500 focus:ring-indigo-500">
                            <option value="stable">{{ $t('slide_announcers.channel_stable') }}</option>
                            <option value="testing">{{ $t('slide_announcers.channel_testing') }}</option>
                            <option value="developer">{{ $t('slide_announcers.channel_developer') }}</option>
                        </select>
                        <p v-if="form.errors.update_channel" class="mt-1 text-xs text-red-600">{{ form.errors.update_channel }}</p>
                    </div>
                    <div class="flex items-end pb-2">
                        <label class="flex items-center gap-2 text-sm text-gray-700">
                            <input v-model="form.auto_update_enabled" type="checkbox"
                                class="rounded border-gray-300 text-indigo-600 focus:ring-indigo-500" />
                            {{ $t('slide_announcers.auto_update') }}
                        </label>
                    </div>
                </div>

                <div>
                    <label class="block text-sm font-medium text-gray-700 mb-1">{{ $t('slide_announcers.slide_duration') }}</label>
                    <input v-model.number="form.interval_seconds" type="number" min="1" step="1" required
                        class="w-32 rounded-lg border border-gray-300 px-3 py-2 text-sm shadow-sm focus:border-indigo-500 focus:ring-indigo-500" />
                    <p class="mt-1 text-xs text-gray-500">{{ $t('slide_announcers.slide_duration_help') }}</p>
                </div>

                <div>
                    <label class="block text-sm font-medium text-gray-700 mb-1">{{ $t('slide_announcers.stream_timeout') }}</label>
                    <input v-model.number="form.stream_timeout_hours" type="number" min="0" max="168" step="1" required
                        class="w-32 rounded-lg border border-gray-300 px-3 py-2 text-sm shadow-sm focus:border-indigo-500 focus:ring-indigo-500" />
                    <p class="mt-1 text-xs text-gray-500">{{ $t('slide_announcers.stream_timeout_help') }}</p>
                </div>

                <!-- LAN Video Receiver — mode/passphrases sync down to the device
                     (and device-side edits sync back up); see
                     App\Support\SlideAnnouncerVideoReceiver. -->
                <div class="rounded-lg border border-gray-200 p-4 space-y-4">
                    <div>
                        <h3 class="flex items-center gap-2 text-sm font-medium text-gray-900">
                            {{ $t('slide_announcers.lan_title') }}
                            <HelpLink topic="lan-video-receiver" />
                        </h3>
                        <p class="text-xs text-gray-500">
                            {{ $t('slide_announcers.lan_help') }}
                        </p>
                    </div>

                    <label class="flex items-center gap-2 text-sm text-gray-700">
                        <input v-model="form.rx_enabled" type="checkbox"
                            class="rounded border-gray-300 text-indigo-600 focus:ring-indigo-500" />
                        {{ $t('slide_announcers.lan_allow') }}
                    </label>
                    <p class="-mt-3 text-xs text-gray-500">{{ $t('slide_announcers.lan_allow_help') }}</p>

                    <div v-if="device.srt_sink_config_pending" class="rounded-md bg-amber-50 px-3 py-2 text-xs text-amber-800">
                        {{ $t('slide_announcers.lan_pending') }}
                    </div>
                    <div v-if="receiver.apply_error" class="rounded-md bg-red-50 px-3 py-2 text-xs text-red-700">
                        {{ $t('slide_announcers.lan_apply_error', { error: receiver.apply_error }) }}
                    </div>

                    <div class="grid grid-cols-1 sm:grid-cols-2 gap-4">
                        <div>
                            <label class="block text-sm font-medium text-gray-700 mb-1">{{ $t('slide_announcers.mode') }}</label>
                            <select v-model="form.rx_mode" class="w-full rounded-lg border border-gray-300 px-3 py-2 text-sm shadow-sm focus:border-indigo-500 focus:ring-indigo-500">
                                <option value="srt">SRT</option>
                                <option value="rist_unicast" :disabled="!ristSupported">{{ $t('slide_announcers.mode_rist_unicast') }}</option>
                                <option value="rist_caller" :disabled="!ristSupported">{{ $t('slide_announcers.mode_rist_caller') }}</option>
                                <option value="rist_multicast" :disabled="!ristSupported">RIST Multicast</option>
                            </select>
                            <p class="mt-1 text-xs text-gray-500">{{ $t(`slide_announcers.mode_hint.${form.rx_mode}`) }}</p>
                            <p v-if="!ristSupported" class="mt-1 text-xs text-gray-500">{{ $t('slide_announcers.rist_unsupported') }}</p>
                            <p v-if="form.errors['srt_sink_config.mode']" class="mt-1 text-xs text-red-600">{{ form.errors['srt_sink_config.mode'] }}</p>
                        </div>
                        <div v-if="isRist">
                            <label class="block text-sm font-medium text-gray-700 mb-1">{{ $t('slide_announcers.encryption') }}</label>
                            <select v-model="form.rx_encryption_bits" class="w-full rounded-lg border border-gray-300 px-3 py-2 text-sm shadow-sm focus:border-indigo-500 focus:ring-indigo-500">
                                <option :value="128">AES-128</option>
                                <option :value="256">AES-256</option>
                            </select>
                            <p class="mt-1 text-xs text-gray-500">{{ $t('slide_announcers.must_match_sender') }}</p>
                        </div>
                    </div>

                    <!-- SRT / RIST Unicast: the device listens, senders connect to it. -->
                    <div v-if="form.rx_mode === 'srt'">
                        <label class="flex items-center gap-2 text-sm font-medium text-gray-700">
                            <input v-model="form.rx_passphrase_required" type="checkbox" class="rounded border-gray-300 text-indigo-600 focus:ring-indigo-500" />
                            {{ $t('slide_announcers.passphrase_required') }}
                        </label>
                        <p v-if="isOpenSrt" class="mt-1 text-xs text-amber-700">{{ $t('slide_announcers.no_passphrase_help') }}</p>
                    </div>
                    <div v-if="!isMulticast && !isCaller && !isOpenSrt">
                        <label class="block text-sm font-medium text-gray-700 mb-1">{{ $t('slide_announcers.passphrase') }}</label>
                        <div class="flex gap-2">
                            <input v-model="form.rx_passphrase" type="text" autocomplete="off" spellcheck="false"
                                class="flex-1 font-mono rounded-lg border border-gray-300 px-3 py-2 text-sm shadow-sm focus:border-indigo-500 focus:ring-indigo-500" />
                            <button type="button" @click="generatePassphrase"
                                class="rounded-lg border border-gray-300 px-3 py-2 text-sm text-gray-700 hover:bg-gray-50">{{ $t('slide_announcers.generate') }}</button>
                        </div>
                        <p class="mt-1 text-xs text-gray-500">{{ $t('slide_announcers.passphrase_help') }}</p>
                        <p v-if="passphraseError" class="mt-1 text-xs text-red-600">{{ passphraseError }}</p>
                        <p v-if="form.errors['srt_sink_config.passphrase']" class="mt-1 text-xs text-red-600">{{ form.errors['srt_sink_config.passphrase'] }}</p>
                    </div>

                    <!-- RIST Caller: the device connects out to a sender that is the RIST listener. -->
                    <div v-else-if="isCaller" class="grid grid-cols-1 sm:grid-cols-[1fr_8rem] gap-4">
                        <div>
                            <label class="block text-sm font-medium text-gray-700 mb-1">{{ $t('slide_announcers.sender_host') }}</label>
                            <input v-model="form.rx_sender_host" type="text" placeholder="obs-pc.local" autocomplete="off" spellcheck="false"
                                class="w-full font-mono rounded-lg border border-gray-300 px-3 py-2 text-sm shadow-sm focus:border-indigo-500 focus:ring-indigo-500" />
                            <p v-if="form.errors['srt_sink_config.sender_host']" class="mt-1 text-xs text-red-600">{{ form.errors['srt_sink_config.sender_host'] }}</p>
                        </div>
                        <div>
                            <label class="block text-sm font-medium text-gray-700 mb-1">{{ $t('slide_announcers.udp_port') }}</label>
                            <input v-model="form.rx_sender_port" type="number" min="1024" max="65534" step="2"
                                class="w-full rounded-lg border border-gray-300 px-3 py-2 text-sm shadow-sm focus:border-indigo-500 focus:ring-indigo-500" />
                            <p v-if="form.errors['srt_sink_config.sender_port']" class="mt-1 text-xs text-red-600">{{ form.errors['srt_sink_config.sender_port'] }}</p>
                        </div>
                        <div class="sm:col-span-2">
                            <label class="block text-sm font-medium text-gray-700 mb-1">{{ $t('slide_announcers.passphrase') }}</label>
                            <input v-model="form.rx_sender_passphrase" type="text" autocomplete="off" spellcheck="false"
                                :placeholder="$t('slide_announcers.passphrase_placeholder')" class="w-full font-mono rounded-lg border border-gray-300 px-3 py-2 text-sm shadow-sm focus:border-indigo-500 focus:ring-indigo-500" />
                            <p v-if="passphraseError" class="mt-1 text-xs text-red-600">{{ passphraseError }}</p>
                            <p v-if="form.errors['srt_sink_config.sender_passphrase']" class="mt-1 text-xs text-red-600">{{ form.errors['srt_sink_config.sender_passphrase'] }}</p>
                        </div>
                    </div>

                    <!-- RIST Multicast: the device joins the group the sender transmits to. -->
                    <div v-else-if="isMulticast" class="grid grid-cols-1 sm:grid-cols-[1fr_8rem] gap-4">
                        <div>
                            <label class="block text-sm font-medium text-gray-700 mb-1">{{ $t('slide_announcers.multicast_ip') }}</label>
                            <input v-model="form.rx_multicast_group" type="text" placeholder="239.1.2.3" autocomplete="off"
                                class="w-full font-mono rounded-lg border border-gray-300 px-3 py-2 text-sm shadow-sm focus:border-indigo-500 focus:ring-indigo-500" />
                            <p v-if="form.errors['srt_sink_config.multicast_group']" class="mt-1 text-xs text-red-600">{{ form.errors['srt_sink_config.multicast_group'] }}</p>
                        </div>
                        <div>
                            <label class="block text-sm font-medium text-gray-700 mb-1">{{ $t('slide_announcers.udp_port') }}</label>
                            <input v-model="form.rx_multicast_port" type="number" min="1024" max="65534" step="2"
                                class="w-full rounded-lg border border-gray-300 px-3 py-2 text-sm shadow-sm focus:border-indigo-500 focus:ring-indigo-500" />
                            <p v-if="form.errors['srt_sink_config.multicast_port']" class="mt-1 text-xs text-red-600">{{ form.errors['srt_sink_config.multicast_port'] }}</p>
                        </div>
                        <div class="sm:col-span-2">
                            <label class="block text-sm font-medium text-gray-700 mb-1">{{ $t('slide_announcers.passphrase') }}</label>
                            <input v-model="form.rx_multicast_passphrase" type="text" autocomplete="off" spellcheck="false"
                                :placeholder="$t('slide_announcers.passphrase_placeholder')" class="w-full font-mono rounded-lg border border-gray-300 px-3 py-2 text-sm shadow-sm focus:border-indigo-500 focus:ring-indigo-500" />
                            <p v-if="passphraseError" class="mt-1 text-xs text-red-600">{{ passphraseError }}</p>
                            <p v-if="form.errors['srt_sink_config.multicast_passphrase']" class="mt-1 text-xs text-red-600">{{ form.errors['srt_sink_config.multicast_passphrase'] }}</p>
                        </div>
                        <p class="sm:col-span-2 text-xs text-amber-700">
                            {{ $t('slide_announcers.multicast_wifi_warning') }}
                        </p>
                    </div>

                    <div class="max-w-md">
                        <label class="block text-sm font-medium text-gray-700 mb-1">{{ isRist ? $t('slide_announcers.rist_buffer') : $t('slide_announcers.srt_latency') }}</label>
                        <div class="flex items-center gap-3">
                            <input type="range" min="0" :max="bufferStops.length - 1" step="1" :value="bufferIndex"
                                class="flex-1 accent-indigo-600" @input="setBuffer(Number($event.target.value))" />
                            <span class="w-16 text-right text-sm text-gray-700">{{ form[bufferField] }} ms</span>
                        </div>
                        <p class="mt-1 text-xs text-gray-500">{{ $t('slide_announcers.buffer_help') }}</p>
                        <p v-if="form.errors['srt_sink_config.srt_latency_ms']" class="mt-1 text-xs text-red-600">{{ form.errors['srt_sink_config.srt_latency_ms'] }}</p>
                        <p v-if="form.errors['srt_sink_config.rist_buffer_ms']" class="mt-1 text-xs text-red-600">{{ form.errors['srt_sink_config.rist_buffer_ms'] }}</p>
                    </div>

                    <div v-if="connectUrl" class="flex items-start gap-2">
                        <span class="text-xs text-gray-500 whitespace-nowrap pt-1">{{ isCaller ? $t('slide_announcers.caller_sender_url') : isMulticast ? $t('slide_announcers.sender_url') : $t('slide_announcers.connect_with') }}</span>
                        <code class="flex-1 min-w-0 break-all rounded bg-gray-100 px-2 py-1 text-xs font-mono text-gray-800">{{ connectUrl }}</code>
                        <button type="button" @click="copyConnectUrl" class="shrink-0 text-xs font-medium text-indigo-600 hover:text-indigo-800">
                            {{ $t('slide_announcers.copy') }}
                        </button>
                    </div>
                    <p v-if="connectUrl && isCaller" class="-mt-2 text-xs text-gray-500">{{ $t('slide_announcers.caller_sender_hint', { host: form.rx_sender_host || '…' }) }}</p>
                    <img v-if="qrDataUrl" :src="qrDataUrl" :alt="$t('slide_announcers.qr_alt')" class="rounded border border-gray-200" width="180" height="180" />
                </div>

                <div>
                    <label class="block text-sm font-medium text-gray-700 mb-1">{{ $t('slide_announcers.settings_pin') }} <span class="text-gray-400 font-normal">{{ $t('slide_announcers.optional') }}</span></label>
                    <input v-model="form.settings_pin" type="text" inputmode="numeric" maxlength="6" :placeholder="$t('slide_announcers.pin_off')"
                        class="w-32 rounded-lg border border-gray-300 px-3 py-2 text-sm shadow-sm focus:border-indigo-500 focus:ring-indigo-500"
                        :class="{ 'border-red-400': !pinValid }" />
                    <p class="mt-1 text-xs text-gray-500">
                        {{ $t('slide_announcers.pin_help') }}
                    </p>
                    <p v-if="!pinValid" class="mt-1 text-xs text-red-600">{{ $t('slide_announcers.pin_invalid') }}</p>
                </div>

                <div>
                    <label class="block text-sm font-medium text-gray-700 mb-1">
                        {{ $t('slide_announcers.custom_settings') }} <span class="text-gray-400 font-normal">{{ $t('slide_announcers.custom_settings_hint') }}</span>
                    </label>
                    <textarea v-model="form.settings_text" rows="6" spellcheck="false"
                        class="w-full rounded-lg border border-gray-300 px-3 py-2 font-mono text-xs shadow-sm focus:border-indigo-500 focus:ring-indigo-500"
                        :class="{ 'border-red-400': !jsonValid }" />
                    <p v-if="!jsonValid" class="mt-1 text-xs text-red-600">{{ $t('slide_announcers.json_invalid') }}</p>
                    <p v-else-if="settingsError" class="mt-1 text-xs text-red-600">{{ settingsError }}</p>
                    <p v-else-if="form.errors.settings" class="mt-1 text-xs text-red-600">{{ form.errors.settings }}</p>
                </div>

                <div class="flex items-center gap-3 pt-2">
                    <button type="submit" :disabled="form.processing || !jsonValid || !pinValid || !!passphraseError"
                        class="rounded-lg bg-indigo-600 px-5 py-2 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50 transition-colors">
                        {{ form.processing ? $t('admin.saving') : $t('admin.save_changes') }}
                    </button>
                    <span v-if="form.recentlySuccessful" class="text-sm text-green-600">{{ $t('slide_announcers.saved') }}</span>
                    <button type="button" @click="unpair" class="ml-auto text-sm font-medium text-red-600 hover:text-red-800">
                        {{ $t('slide_announcers.unpair_this') }}
                    </button>
                </div>
            </form>

            <!-- Heartbeat history -->
            <div class="rounded-xl border border-gray-200 bg-white overflow-hidden shadow-sm">
                <h2 class="px-6 pt-6 text-sm font-semibold text-gray-500 uppercase tracking-wide">{{ $t('slide_announcers.heartbeats') }}</h2>
                <table v-if="heartbeats.length" class="min-w-full divide-y divide-gray-200 text-sm mt-4">
                    <thead class="bg-gray-50">
                        <tr>
                            <th class="px-4 py-2 text-left font-medium text-gray-500">{{ $t('slide_announcers.hb_time') }}</th>
                            <th class="px-4 py-2 text-left font-medium text-gray-500">{{ $t('slide_announcers.hb_app') }}</th>
                            <th class="px-4 py-2 text-left font-medium text-gray-500">{{ $t('slide_announcers.hb_os') }}</th>
                            <th class="px-4 py-2 text-left font-medium text-gray-500">{{ $t('slide_announcers.hb_ip') }}</th>
                            <th class="px-4 py-2 text-left font-medium text-gray-500">{{ $t('slide_announcers.hb_temp') }}</th>
                        </tr>
                    </thead>
                    <tbody class="divide-y divide-gray-100">
                        <tr v-for="(hb, i) in heartbeats" :key="i">
                            <td class="px-4 py-2 text-gray-600 whitespace-nowrap">{{ formatDate(hb.created_at) }}</td>
                            <td class="px-4 py-2 text-gray-600">{{ hb.app_version || '—' }}</td>
                            <td class="px-4 py-2 text-gray-600">{{ hb.os_version || '—' }}</td>
                            <td class="px-4 py-2 text-gray-600">{{ hb.ip_address || '—' }}</td>
                            <td class="px-4 py-2 text-gray-600">{{ hb.cpu_temp_c != null ? `${hb.cpu_temp_c}°C` : '—' }}</td>
                        </tr>
                    </tbody>
                </table>
                <p v-else class="px-6 py-8 text-center text-sm text-gray-500">{{ $t('slide_announcers.no_heartbeats') }}</p>
            </div>
        </div>
    </AuthenticatedLayout>
</template>
