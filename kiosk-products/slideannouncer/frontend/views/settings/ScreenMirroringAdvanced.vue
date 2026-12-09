<script setup>
// Settings > Features > Screen Mirroring > Advanced Options: which AirShow
// protocols are on (backend/airshow.py `protocols`; the device script turns the
// off ones into `airshow --disable ...`).
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import ToggleSwitch from '@core/components/ToggleSwitch.vue'
import { api } from '../../api.js'

const { t } = useI18n()

// Same names AirShow's --enable/--disable take.
const PROTOCOLS = ['airplay', 'cast', 'miracast', 'wifi-direct-sources', 'dlna', 'airshow']

const status = ref(null)
const error = ref(null)
const saving = ref(null)

const disabled = computed(() => status.value?.disabled_protocols || [])
// Android's Wi-Fi Direct path rides on Miracast: off with it, and not switchable alone.
const dependsOnMiracast = (name) => name === 'wifi-direct-sources'
const isOn = (name) =>
  !disabled.value.includes(name) && !(dependsOnMiracast(name) && disabled.value.includes('miracast'))
const allOff = computed(() => status.value && PROTOCOLS.every((p) => disabled.value.includes(p)))

async function load() {
  try {
    status.value = await api.airshowStatus()
  } catch (err) {
    error.value = err.message
  }
}

async function toggle(name, on) {
  if (saving.value || !status.value) return
  saving.value = name
  error.value = null
  const next = on ? disabled.value.filter((p) => p !== name) : [...disabled.value, name]
  try {
    status.value = await api.setAirshowProtocols(next)
  } catch (err) {
    error.value = err.message
  } finally {
    saving.value = null
  }
}

// 'wifi-direct-sources' -> locale key 'wifiDirectSources'
const key = (name) => name.replace(/-(\w)/g, (_, c) => c.toUpperCase())

onMounted(load)
</script>

<template>
  <div class="settings-page">
    <section class="tile panel">
      <div class="panel-title"><h2>{{ t('settings.airshowAdvanced.title') }}</h2></div>
      <p v-if="status && !status.installed" class="pill warn note">{{ t('settings.airshow.notInstalled') }}</p>
      <template v-else>
        <h3 class="subtitle">{{ t('settings.airshowAdvanced.protocolsTitle') }}</h3>
        <p class="hint">{{ t('settings.airshowAdvanced.protocolsHint') }}</p>

        <div v-for="name in PROTOCOLS" :key="name" class="feature">
          <div class="feature-text">
            <span class="feature-name">{{ t(`settings.airshowAdvanced.${key(name)}`) }}</span>
            <span class="hint">{{ t(`settings.airshowAdvanced.${key(name)}Hint`) }}</span>
          </div>
          <ToggleSwitch
            :model-value="isOn(name)"
            :disabled="!status || saving === name || (dependsOnMiracast(name) && disabled.includes('miracast'))"
            @update:model-value="toggle(name, $event)"
          />
        </div>

        <p v-if="allOff" class="pill warn note">{{ t('settings.airshowAdvanced.allOff') }}</p>
        <p class="hint note">{{ t('settings.airshowAdvanced.applied') }}</p>
      </template>
      <p v-if="error" class="pill warn note">{{ error }}</p>
    </section>
  </div>
</template>

<style scoped>
.hint { color: var(--text-dim); margin: 0; font-size: 0.9rem; }
.note { margin: 0.6rem 0 0; }
.subtitle { margin: 0.2rem 0 0.4rem; font-size: 1.05rem; }
.feature { display: flex; align-items: center; gap: 1.5rem; padding: 0.6rem 0; }
.feature + .feature { border-top: var(--line) solid var(--border); }
.feature-text { flex: 1; display: flex; flex-direction: column; align-items: flex-start; gap: 0.2rem; }
.feature-name { font-weight: 600; }
</style>
