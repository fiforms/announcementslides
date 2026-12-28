<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { api } from '../../api.js'
import Dropdown from '@core/components/Dropdown.vue'

const { t } = useI18n()

const status = ref(null)
// Edited fields, saved together; status polling never overwrites them.
const draft = ref(null)
const saving = ref(false)
const error = ref(null)

const modeOptions = computed(() => [
  { value: 'srt_listen', label: t('settings.videoSender.modeListen') },
  { value: 'srt_send', label: t('settings.videoSender.modeSrt') },
  { value: 'rist_send', label: t('settings.videoSender.modeRist') },
])
const bitrateOptions = [3000, 6000, 9000, 12000].map((value) => ({ value, label: `${value / 1000} Mbps` }))
const latencyOptions = [60, 120, 240, 450, 1000].map((value) => ({ value, label: `${value} ms` }))

function fill(data) {
  status.value = data
  const { mode, host, port, passphrase, bitrate_kbps, latency_ms } = data
  draft.value = { mode, host, port, passphrase, bitrate_kbps, latency_ms }
}

async function save(changes) {
  saving.value = true
  error.value = null
  try {
    fill(await api.setVideoSender(changes))
  } catch (err) {
    error.value = err.message
  } finally {
    saving.value = false
  }
}

let timer = null
async function poll() {
  try {
    const data = await api.videoSenderStatus()
    if (draft.value) status.value = data
    else fill(data)
  } catch {
    // keep what is shown; the next poll tries again
  }
}

onMounted(() => {
  poll()
  timer = setInterval(poll, 2000)
})
onUnmounted(() => clearInterval(timer))
</script>

<template>
  <div class="settings-page">
    <section class="tile panel">
      <div class="panel-title"><h2>{{ t('settingsLayout.videoSender') }}</h2></div>
      <p class="hint">{{ t('settings.videoSender.intro') }}</p>

      <template v-if="draft">
        <p class="pill" :class="{ warn: status.state !== 'running' }">
          {{ t('settings.videoSender.state.label') }}:
          {{ t(`settings.videoSender.state.${status.state}`) }}
          <template v-if="status.width">({{ status.width }}×{{ status.height }}, {{ status.fps }} fps)</template>
          <template v-if="status.error"> — {{ status.error }}</template>
        </p>

        <div class="form-grid">
          <span class="label">{{ t('settings.videoSender.mode') }}</span>
          <div class="row">
            <Dropdown :model-value="draft.mode" :options="modeOptions" :disabled="saving" @update:model-value="save({ mode: $event })" />
          </div>

          <template v-if="draft.mode !== 'srt_listen'">
            <span class="label">{{ t('settings.videoSender.host') }}</span>
            <div class="row"><input v-model="draft.host" type="text" class="grow" autocomplete="off" spellcheck="false" /></div>
          </template>

          <span class="label">{{ t('settings.videoSender.port') }}</span>
          <div class="row"><input v-model.number="draft.port" type="text" inputmode="numeric" autocomplete="off" class="port" /></div>

          <span class="label">{{ t('settings.videoSender.passphrase') }}</span>
          <div class="row"><input v-model="draft.passphrase" type="text" class="grow" autocomplete="off" spellcheck="false" /></div>
          <p class="hint mode-hint">{{ t('settings.videoSender.passphraseHint') }}</p>

          <span class="label">{{ t('settings.videoSender.bitrate') }}</span>
          <div class="row">
            <Dropdown :model-value="draft.bitrate_kbps" :options="bitrateOptions" :disabled="saving" @update:model-value="save({ bitrate_kbps: $event })" />
          </div>

          <span class="label">{{ t('settings.videoSender.latency') }}</span>
          <div class="row">
            <Dropdown :model-value="draft.latency_ms" :options="latencyOptions" :disabled="saving" @update:model-value="save({ latency_ms: $event })" />
          </div>

          <template v-if="status.viewer_url">
            <span class="label">{{ t('settings.videoSender.viewer') }}</span>
            <div class="row"><code>{{ status.viewer_url }}</code></div>
          </template>
        </div>

        <button type="button" class="tile action" :disabled="saving" @click="save({ host: draft.host, port: draft.port || undefined, passphrase: draft.passphrase })">
          {{ t('settings.videoSender.save') }}
        </button>
        <p v-if="error" class="pill warn">{{ error }}</p>
      </template>
    </section>
  </div>
</template>

<style scoped>
.hint { color: var(--text-dim); margin: 0; font-size: 0.9rem; }
.label { color: var(--text-dim); font-weight: 600; }
/* Matches the LAN Video Receiver page (SrtSink.vue). */
.form-grid {
  display: grid;
  grid-template-columns: 8rem minmax(0, 1fr);
  align-items: center;
  gap: 0.6rem 1rem;
  margin: 0.9rem 0;
}
.row {
  display: flex;
  align-items: center;
  gap: 0.75rem;
  min-width: 0;
}
.grow { flex: 1; min-width: 0; }
.mode-hint { grid-column: 2; margin-top: -0.2rem; }
code {
  padding: 0.4rem 0.7rem;
  background: var(--bg);
  border-radius: 0.4rem;
  font-size: 0.85rem;
  overflow-wrap: anywhere;
}
input[type="text"] {
  padding: 0.5rem 0.8rem;
  font-size: 1rem;
}
input.port { width: 7rem; }
.action {
  padding: 0.55rem 1.1rem;
  font-size: 0.95rem;
}
</style>
