<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { api } from '../api.js'
import { setLocale } from '@core/i18n.js'
import { setSetupRequired } from '@core/setupState.js'
import { settings, refreshShows, activeShow } from '../slideshowState.js'
import { menuOpen } from '@core/menuOverlay.js'
import { startSrtStream, stopSrtStream, setDebugOverlay } from '../srtStreamPlayer.js'
import SlideStage from '../components/SlideStage.vue'
import ShowFrameLayer from '../components/ShowFrameLayer.vue'
import FrameAudio from '../components/FrameAudio.vue'
import SlideMenu from '../components/SlideMenu.vue'

const router = useRouter()
const { t } = useI18n()

// Unattended kiosk display — mirrors the web slideshow's crossfade/timing
// (resources/js/Components/SlideshowModal.vue: 10s default interval, 1s
// crossfade) but with no on-screen controls, since there's no one at the
// TV to click them. Settings/unpair stay reachable only via the Menu
// button (remoteNav.js's global MENU_KEYS listener), per SLIDE_ANNOUNCER.md
// "Kiosk display": "not exposed on the main slideshow."

const REFRESH_INTERVAL_MS = 60000 // matches sync.py's own poll cadence — no point checking faster
const STATUS_INTERVAL_MS = 15000
// Much shorter than STATUS_INTERVAL_MS: a typical external clip
// (system/scripts/srt-sink-monitor.py) runs for just a handful of
// seconds, so the 15s status poll would often miss the whole thing
// entirely. This hits a trivial local file-backed endpoint, not
// heartbeat/sync, so polling it every second is cheap.
const EXTERNAL_PLAYBACK_POLL_MS = 1000
const DEFAULT_INTERVAL_SECONDS = 10
const VOLUME_INDICATOR_HOLD_MS = 1500
// Volume/mute is applied by a separate process (volume-key-monitor.py)
// that this page has no other way to hear about — but Chromium receives
// the same raw AudioVolumeUp/Down/Mute keydowns volume-key-monitor.py
// reads from evdev (confirmed via Settings > Key Debug), since evdev
// nodes aren't exclusively grabbed. So rather than polling on a fixed
// interval, this page just listens for the same keys and polls once,
// after a short settle delay — long enough for volume-key-monitor.py to
// debounce, call wpctl, and persist the new value first (see that
// script's own DEBOUNCE_SECONDS). A key held down (autorepeat) re-arms
// the delay each time rather than polling per repeat, so a press-and-hold
// still ends in exactly one poll, right after release.
const VOLUME_POLL_SETTLE_MS = 250
const VOLUME_KEYS = ['AudioVolumeUp', 'AudioVolumeDown', 'AudioVolumeMute']
// Safety margin added on top of a play_through video's own reported
// duration for the fallback advance below — covers normal decode/paint
// latency, not a real wait.
const PLAY_THROUGH_FALLBACK_BUFFER_MS = 3000

// Manual slide navigation. Down and MediaTrackNext ("skip forward") advance
// one slide; Up and MediaTrackPrevious ("skip back") go back one slide.
// Right/MediaFastForward and Left/MediaRewind instead seek within a playing
// video (see seekOrGoToIndex) — falling back to next/prev slide when the
// current slide isn't a video. Confirmed via Settings > Key Debug on real
// hardware — the remote has 4 distinct media buttons, not aliases of one
// another. Space and P are a plain-keyboard equivalent to the remote's
// MediaPlayPause button, for anyone testing/operating this without the
// physical remote.
const NEXT_SLIDE_KEYS = ['ArrowDown', 'MediaTrackNext']
const PREV_SLIDE_KEYS = ['ArrowUp', 'MediaTrackPrevious']
const SEEK_FORWARD_KEYS = ['ArrowRight', 'MediaFastForward']
const SEEK_BACK_KEYS = ['ArrowLeft', 'MediaRewind']
// Home and Back both restart the current show rather than navigating away —
// remoteNav.js's global listener defers to this view for these keys while
// on /kiosk with the Menu overlay closed (see remoteNav.js).
const RESTART_KEYS = ['Home', 'BrowserHome', 'BrowserBack', 'GoBack', 'Back']
const PLAY_PAUSE_KEYS = ['MediaPlayPause', ' ', 'p', 'P']
// Seeking ramps up to a bigger step after rapid repeat presses in the same
// direction, so a long video can be scrubbed without endless button mashing.
const SEEK_STEP_SECONDS = 15
const SEEK_FAST_STEP_SECONDS = 30
const SEEK_RAPID_WINDOW_MS = 1500
const SEEK_INDICATOR_HOLD_MS = 1500

// The active show's slides (pinned, else Main, else the first show — see
// slideshowState.js's activeShow()). Everything below keeps working
// against a flat "playlist" of slide entries; only how that list gets
// selected out of the multi-show sync response has changed.
const playlist = computed(() => activeShow()?.slides || [])
// The show's frame (background under, overlay + widgets over every slide),
// mounted once outside the per-slide fade — see ShowFrameLayer.vue.
const frame = computed(() => activeShow()?.frame || null)
// A "menu" show (play_mode 'menu', e.g. a numbered video series) isn't played
// in sequence: the playlist is a grid to pick from (SlideMenu.vue), a picked
// slide plays once and holds (a video freezes on its last frame), and Back
// returns to the grid. `picked` is true while a chosen slide is on screen.
const isMenu = computed(() => activeShow()?.play_mode === 'menu')
const picked = ref(false)
const showGrid = computed(() => isMenu.value && !picked.value && playlist.value.length > 0)
const status = ref(null)
const currentIndex = ref(0)
const paused = ref(false)
// True only while local-app/backend/srt_stream_bridge.py is actively
// forwarding an external SRT feed (see EXTERNAL_PLAYBACK_POLL_MS). Unlike
// the old mpv/DRM-takeover sink, the feed plays inline in this same page
// (see srtStreamPlayer.js) rather than on a surface outside Chromium
// entirely — but this flag still exists separately from `paused`, same
// reasoning as the menuOpen watch below: it must not clobber (or be
// clobbered by) whatever the user's own paused/unpaused state was going
// into the external playback.
const externalPlaybackActive = ref(false)

// Idle interlock for streamed backgrounds (a live channel or a YouTube
// background): after `stream_timeout_hours` (device setting, default 5,
// 0 = never) with no remote activity, the stream is stopped outright —
// ShowFrameLayer's `halted` unmounts it, so nothing keeps downloading in
// an empty building — and a notice asks for any button to continue. Any
// key press, or picking another show, counts as activity. Slides and
// uploaded background videos play from local storage and aren't affected.
// The clock restarts if the kiosk page reloads.
const DEFAULT_STREAM_TIMEOUT_HOURS = 5
const STREAM_CHECK_MS = 60 * 1000
const streamsLive = computed(() => !!(frame.value?.channel || frame.value?.youtube_url))
const streamTimeoutHours = computed(() => {
  const hours = Number(settings.value?.stream_timeout_hours ?? DEFAULT_STREAM_TIMEOUT_HOURS)
  return Number.isFinite(hours) && hours > 0 ? hours : 0
})
const streamHalted = ref(false)
let lastActivityAt = Date.now()
let streamCheckTimer = null
function noteActivity() {
  lastActivityAt = Date.now()
}
function checkStreamTimeout() {
  if (streamHalted.value || !streamsLive.value || !streamTimeoutHours.value) return
  if (Date.now() - lastActivityAt >= streamTimeoutHours.value * 3600 * 1000) streamHalted.value = true
}
watch(() => activeShow()?.id, () => {
  noteActivity()
  streamHalted.value = false
})

// What the platform's updaters must not interrupt (backend/update_hold.py):
// report, every few seconds, the two things only this page can see — a video
// picked from a menu show that hasn't finished, and a live channel on screen.
// A live channel only counts once someone has pressed a key (`interacted`,
// from real key presses only — not the show change at startup), so one that is
// up merely because it was pinned at the last shutdown never blocks an update.
const PLAYBACK_REPORT_MS = 5 * 1000
let interactedSinceLoad = false
let playbackReportTimer = null
function noteKeyPress() {
  const first = !interactedSinceLoad
  interactedSinceLoad = true
  noteActivity()
  if (first) reportPlayback()
}
function playbackState() {
  return {
    play_once_video: isMenu.value && picked.value && isVideoSlide(currentSlide.value) && !activeVideo()?.ended,
    live_channel: streamsLive.value && !streamHalted.value,
    interacted: interactedSinceLoad,
  }
}
async function reportPlayback() {
  try {
    await api.playbackState(playbackState())
  } catch {
    // The backend treats a silent page as one that isn't playing anything, which
    // errs toward letting an update through — retry on the next tick.
  }
}
const volume = ref(100)
const muted = ref(false)
const showVolumeIndicator = ref(false)
const showSeekIndicator = ref(false)
const seekPositionSeconds = ref(0)
const seekDurationSeconds = ref(0)
const srtVideoEl = ref(null)
let lastSeekAt = 0
let lastSeekDirection = 0

let advanceTimer = null
let refreshTimer = null
let statusTimer = null
let externalPlaybackTimer = null
let volumeSettleTimer = null
let volumeHideTimer = null
let seekHideTimer = null
let playThroughFallbackTimer = null
// False until the first poll lands, so that poll can set the baseline
// silently instead of popping the indicator up on page load.
let hasVolumeBaseline = false

// Slides are never built on screen. Each one is mounted as a hidden
// SlideStage first and only faded in once everything on it (image/video,
// overlay, widgets) has loaded and painted — the same scheme as the web
// slideshow (resources/js/Components/SlideshowModal.vue). The next slide is
// mounted ahead of time as soon as the current one is up, so a normal
// advance swaps instantly; if it isn't ready when the interval fires, the
// current slide simply stays up until it is.
//
// A stage record is { id, index, slide, visible, leaving }. `visible` stages
// are on screen (the active one, plus the outgoing one while the new one
// fades in over it); at most one non-visible, non-leaving stage — the
// incoming one — exists. A `leaving` stage is fading out (used when the new
// slide has no image to cover the old one).
// The slide is a snapshot, so a playlist refresh never alters what's on
// screen mid-slide.
const FADE_MS = 1000
let stageSeq = 0
const stages = ref([])
const activeId = ref(null)
const stageRefs = new Map()
const readyIds = new Set()
const leaveTimers = new Set()
// True once something asked to move to the incoming slide (the interval
// fired, or a key was pressed): swap as soon as it is ready. Also true
// until the very first slide is up.
let swapRequested = false

const activeStage = computed(() => stages.value.find((s) => s.id === activeId.value) ?? null)
const currentSlide = computed(() => activeStage.value?.slide ?? null)
const incomingStage = () => stages.value.find((s) => !s.visible && !s.leaving) ?? null
const activeVideo = () => stageRefs.get(activeId.value)?.videoEl ?? null

// Where the show is heading: the incoming slide if a move is pending, so
// pressing Next twice quickly skips two slides rather than one.
const targetIndex = () => (swapRequested && incomingStage()) ? incomingStage().index : currentIndex.value

function setStageRef(id, instance) {
  if (instance) stageRefs.set(id, instance)
  else stageRefs.delete(id)
}

function dropStage(id) {
  stages.value = stages.value.filter((s) => s.id !== id)
  readyIds.delete(id)
}

function ensureIncoming(index) {
  const existing = incomingStage()
  if (existing?.index === index) return
  if (existing) dropStage(existing.id)
  const slide = playlist.value[index]
  // A menu pick plays once and holds on its last frame, never loops.
  stages.value.push({ id: ++stageSeq, index, slide: isMenu.value ? { ...slide, video_playback_mode: 'hold_last_frame' } : slide, visible: false, leaving: false })
}

function prefetchNext() {
  const len = playlist.value.length
  if (isMenu.value) return
  if (len > 1) ensureIncoming((currentIndex.value + 1) % len)
}

function onStageReady(id) {
  readyIds.add(id)
  trySwap()
}

function trySwap() {
  const next = incomingStage()
  if (!swapRequested || !next || !readyIds.has(next.id)) return
  swapRequested = false
  const previous = activeStage.value
  next.visible = true
  activeId.value = next.id
  currentIndex.value = next.index
  if (previous) {
    // A slide with no image can't cover the old one, so fade the old one
    // out alongside the new one fading in; otherwise the new one covers it.
    if (!next.slide.media_url) {
      previous.leaving = true
      previous.visible = false
    }
    // Drop the old stage once the transition has finished.
    const timer = setTimeout(() => { leaveTimers.delete(timer); dropStage(previous.id) }, FADE_MS + 100)
    leaveTimers.add(timer)
  }
  restartAdvanceTimer()
  armPlayThroughFallback()
  prefetchNext()
}

function resetStages() {
  leaveTimers.forEach(clearTimeout)
  leaveTimers.clear()
  stages.value = []
  stageRefs.clear()
  readyIds.clear()
  activeId.value = null
  currentIndex.value = 0
  picked.value = false
  swapRequested = playlist.value.length > 0 && !isMenu.value
  if (swapRequested) ensureIncoming(0)
}

// Menu shows: play the slide picked from the grid, alone.
let pickedSlideId = null
function playFromMenu(index) {
  pickedSlideId = playlist.value[index]?.id ?? null
  picked.value = true
  goToIndex(index)
}

// Back from a picked slide: drop it and show the grid again, highlighting
// what was just watched.
function backToMenu() {
  // By id: a sync may have reordered the list while the slide played.
  const found = playlist.value.findIndex((s) => s.id === pickedSlideId)
  const keep = found >= 0 ? found : currentIndex.value
  clearPlayThroughFallback()
  leaveTimers.forEach(clearTimeout)
  leaveTimers.clear()
  stages.value = []
  stageRefs.clear()
  readyIds.clear()
  activeId.value = null
  swapRequested = false
  currentIndex.value = keep
  if (seekHideTimer) { clearTimeout(seekHideTimer); seekHideTimer = null }
  showSeekIndicator.value = false
  picked.value = false
}

// What the stages were built from. refreshShows() hands back fresh objects
// every sync, so compare content: only a real change should discard the
// prepared slide.
const playlistSignature = computed(() => JSON.stringify(playlist.value))

// Picking a different show from the Menu is a wholesale replacement, not a
// playlist refresh: the slide on screen belongs to the old show, so start the
// new one from its first slide. Without this the old slide stayed up (and, if
// it was a single slide or a play-through video, no advance timer ran to ever
// leave it). Restarting also clears any stale prefetched stage.
watch(() => activeShow()?.id, (id, prev) => {
  if (prev === undefined || id === prev) return
  resetStages()
  restartAdvanceTimer()
})

// A sync can flip a show between sequence and menu under a running player.
watch(isMenu, () => {
  resetStages()
  restartAdvanceTimer()
})

watch(playlistSignature, () => {
  const list = playlist.value
  if (!list.length) {
    resetStages()
    return
  }
  if (currentIndex.value >= list.length) currentIndex.value = 0
  if (!activeStage.value) {
    // A picked menu slide still loading isn't a reason to throw the pick away.
    if (!(isMenu.value && picked.value)) resetStages()
    return
  }
  const incoming = incomingStage()
  if (incoming) {
    dropStage(incoming.id)
    if (swapRequested) ensureIncoming(Math.min(incoming.index, list.length - 1))
  }
  if (!swapRequested) prefetchNext()
})

function isVideoSlide(slide) {
  return !!slide?.mime_type?.startsWith('video/')
}

function formatTime(seconds) {
  const safe = Number.isFinite(seconds) && seconds > 0 ? seconds : 0
  const mins = Math.floor(safe / 60)
  const secs = Math.floor(safe % 60)
  return `${mins}:${String(secs).padStart(2, '0')}`
}

const needsAttention = computed(() => {
  if (!status.value) return false
  if (!status.value.paired) return true
  return !!status.value.sync?.last_error
})

// How long a slide holds: its own time within the show, else the show's delay.
// A server that predates per-show timing sends neither; it still sends the
// device's old `settings.interval_seconds`, then the built-in default.
function slideIntervalMs(slide = currentSlide.value) {
  const positive = (n) => (typeof n === 'number' && n > 0 ? n : null)
  const seconds = positive(slide?.delay_seconds)
    ?? positive(activeShow()?.delay_seconds)
    ?? positive(settings.value?.interval_seconds)
    ?? DEFAULT_INTERVAL_SECONDS
  return seconds * 1000
}

function clearPlayThroughFallback() {
  if (playThroughFallbackTimer) {
    clearTimeout(playThroughFallbackTimer)
    playThroughFallbackTimer = null
  }
}

function restartAdvanceTimer() {
  if (advanceTimer) clearTimeout(advanceTimer)
  advanceTimer = null
  // Waiting for the next slide to load: the countdown restarts when it
  // appears (trySwap), not before.
  if (swapRequested) return
  // A menu pick never advances on its own.
  if (isMenu.value || paused.value || externalPlaybackActive.value || playlist.value.length <= 1) return
  // A 'play_through' video advances from its 'ended' event (onVideoEnded)
  // instead of a fixed delay — skip the interval entirely for it.
  const slide = currentSlide.value
  if (isVideoSlide(slide) && slide.video_playback_mode === 'play_through') return
  // Routed through goToIndex (which calls back into this function) rather
  // than mutating currentIndex directly, so a tick that lands on a
  // play_through video is recognized immediately — otherwise this same
  // interval, started for a run of non-video/non-play_through slides,
  // would keep ticking on its old schedule straight through a
  // play_through video it was never restarted for, and cut it off
  // mid-playback instead of waiting for onVideoEnded.
  // A one-shot timeout, not an interval: each slide can hold for a different
  // time, and every advance re-arms the timer for the slide it lands on.
  advanceTimer = setTimeout(() => {
    advanceTimer = null
    goToIndex(targetIndex() + 1)
  }, slideIntervalMs())
}

function onVideoEnded() {
  clearPlayThroughFallback()
  const slide = currentSlide.value
  if (isVideoSlide(slide) && slide.video_playback_mode === 'play_through') {
    goToIndex(currentIndex.value + 1)
  }
  // hold_last_frame: no-op — the <video> (not looping) naturally freezes on
  // its last frame until the interval-based advance (if any) fires.
}

// A play_through video is supposed to advance from onVideoEnded's 'ended'
// listener — but on real hardware, a video has been observed to visibly
// freeze on its last frame without 'ended' ever firing (most likely a
// codec/decode quirk or imprecise container duration metadata specific to
// that file/device combination, not reproducible from the code alone).
// On the web slideshow that's recoverable (a person just clicks Next);
// on an unattended kiosk it's stuck until someone walks up with the
// remote. So when a play_through video comes on screen (its stage has
// already preloaded it, so the duration is known), this schedules a
// fallback advance at the video's own reported duration (plus a small
// buffer for normal decode/paint latency) — a no-op if 'ended' fires first
// (onVideoEnded clears it), and a no-op if the slide has already moved on
// for some other reason (manual nav, playlist refresh) by the time it fires.
function armPlayThroughFallback() {
  clearPlayThroughFallback()
  const slide = currentSlide.value
  if (!isVideoSlide(slide) || slide.video_playback_mode !== 'play_through') return
  const el = activeVideo()
  const expectedIndex = currentIndex.value
  const durationMs = Number.isFinite(el?.duration) ? el.duration * 1000 : slideIntervalMs()
  playThroughFallbackTimer = setTimeout(() => {
    if (currentIndex.value === expectedIndex) goToIndex(expectedIndex + 1)
  }, durationMs + PLAY_THROUGH_FALLBACK_BUFFER_MS)
}

function onStageEnded(id) {
  if (id === activeId.value) onVideoEnded()
}

async function refreshPlaylist() {
  try {
    await refreshShows()
    // A changed playlist is picked up by the playlistSignature watch.
    restartAdvanceTimer()
  } catch {
    // Leave whatever's already on screen — mirrors sync.py leaving the
    // on-disk cache untouched on failure. A fetch hiccup here shouldn't
    // blank a display that's otherwise fine.
  }
}

// Every manual nav or auto-advance goes through here. The countdown is
// stopped while the target slide gets ready and restarts when it appears
// (trySwap), so the interval waits a full slideIntervalMs() on the new
// slide. Landing on the slide already showing (restartShow() while on slide
// 1, a one-slide show) just restarts the countdown.
function goToIndex(index) {
  const len = playlist.value.length
  if (len === 0) return
  // Menu shows move only by picking from the grid: no next/previous/loop.
  if (isMenu.value && !picked.value) return
  const target = ((index % len) + len) % len
  if (advanceTimer) clearTimeout(advanceTimer)
  advanceTimer = null
  clearPlayThroughFallback()
  if (target === currentIndex.value && activeStage.value) {
    swapRequested = false
    restartAdvanceTimer()
    armPlayThroughFallback()
    prefetchNext()
  } else {
    swapRequested = true
    ensureIncoming(target)
    trySwap()
  }
  // A slide change makes any in-progress seek indicator stale (wrong video).
  if (seekHideTimer) { clearTimeout(seekHideTimer); seekHideTimer = null }
  showSeekIndicator.value = false
}

// Left/Right (and MediaRewind/MediaFastForward) seek a playing video by
// SEEK_STEP_SECONDS; a second press in the same direction within
// SEEK_RAPID_WINDOW_MS escalates to SEEK_FAST_STEP_SECONDS so a long video
// can be scrubbed quickly. On a non-video slide there's nothing to seek, so
// these keys fall back to plain next/prev slide navigation instead.
function seekOrGoToIndex(direction) {
  const el = activeVideo()
  if (!el) {
    if (!isMenu.value) goToIndex(targetIndex() + direction)
    return
  }
  const now = Date.now()
  const rapid = lastSeekDirection === direction && (now - lastSeekAt) < SEEK_RAPID_WINDOW_MS
  const step = rapid ? SEEK_FAST_STEP_SECONDS : SEEK_STEP_SECONDS
  lastSeekAt = now
  lastSeekDirection = direction
  const max = Number.isFinite(el.duration) ? el.duration : Infinity
  el.currentTime = Math.min(Math.max(el.currentTime + direction * step, 0), max)
  showSeekIndicatorFor(el)
}

// Position/duration bar shown briefly on each seek press — there's no
// pointer on the kiosk remote to scrub a native <video> progress bar with,
// so this is the only way to see where a seek landed. Re-arms on every
// press rather than a fixed duration, so a run of rapid presses keeps it
// visible throughout instead of flickering off between them.
function showSeekIndicatorFor(el) {
  seekPositionSeconds.value = el.currentTime
  seekDurationSeconds.value = Number.isFinite(el.duration) ? el.duration : 0
  showSeekIndicator.value = true
  if (seekHideTimer) clearTimeout(seekHideTimer)
  seekHideTimer = setTimeout(() => { showSeekIndicator.value = false }, SEEK_INDICATOR_HOLD_MS)
}

// Home/Back restart the show: jump to slide 1 and, if we're already there,
// reset the video's playback position too (goToIndex's own remount handles
// the "already elsewhere" case, since a fresh <video> starts at 0 anyway).
function restartShow() {
  // Back in a menu show returns to the grid (and does nothing once there).
  if (isMenu.value) {
    if (picked.value) backToMenu()
    return
  }
  const wasIndex = currentIndex.value
  goToIndex(0)
  if (wasIndex === 0) {
    const el = activeVideo()
    if (el) {
      el.currentTime = 0
      if (!paused.value) el.play().catch(() => {})
    }
  }
}

function togglePause() {
  paused.value = !paused.value
  restartAdvanceTimer()
  const el = activeVideo()
  if (el) {
    if (paused.value) el.pause()
    else el.play().catch(() => {})
  }
}

// Stop auto-advancing while the Menu overlay is open — a slide change
// underneath the scrim is distracting, and it'd also disrupt whatever the
// user is doing in the overlay if it landed on a play_through video's
// fallback timer. Deliberately doesn't touch `paused`, so this is
// invisible to the user (no "Paused" indicator) and playback resumes
// exactly where it would have been once the overlay closes.
watch(menuOpen, (open) => {
  if (open) {
    if (advanceTimer) clearTimeout(advanceTimer)
    advanceTimer = null
    clearPlayThroughFallback()
  } else {
    restartAdvanceTimer()
  }
})

// Stop everything — including any playing slide video's audio, unlike
// the menuOpen watch above — while an external feed is on screen, and
// mount/unmount the SRT player itself (srtStreamPlayer.js) against the
// dedicated <video ref="srtVideoEl"> below. Otherwise the slideshow would
// keep advancing underneath the external feed and, worse, keep playing a
// video slide's audio mixed with the external feed's own sound.
watch(externalPlaybackActive, (active) => {
  if (active) {
    if (advanceTimer) clearTimeout(advanceTimer)
    advanceTimer = null
    clearPlayThroughFallback()
    activeVideo()?.pause()
    if (srtVideoEl.value) startSrtStream(srtVideoEl.value)
  } else {
    stopSrtStream()
    restartAdvanceTimer()
    if (!paused.value) activeVideo()?.play().catch(() => {})
  }
}, { flush: 'post' })

function onKeydown(event) {
  // The Menu overlay (MenuOverlay.vue) is drawn on top of this view without
  // unmounting it, so this listener would otherwise still see the same
  // arrow-key presses the overlay uses for its own navigation and advance/
  // rewind slides underneath it — distracting since the kiosk display is
  // still visible behind the scrim. remoteNav.js's global listener handles
  // the overlay's own focus movement separately.
  if (menuOpen.value || externalPlaybackActive.value) return
  // A stopped stream resumes on any button; that press does nothing else
  // (so Home/Back don't also restart the show).
  if (streamHalted.value) {
    event.preventDefault()
    streamHalted.value = false
    return
  }
  if (NEXT_SLIDE_KEYS.includes(event.key)) { event.preventDefault(); if (!isMenu.value) goToIndex(targetIndex() + 1) }
  else if (PREV_SLIDE_KEYS.includes(event.key)) { event.preventDefault(); if (!isMenu.value) goToIndex(targetIndex() - 1) }
  else if (SEEK_FORWARD_KEYS.includes(event.key)) { event.preventDefault(); seekOrGoToIndex(1) }
  else if (SEEK_BACK_KEYS.includes(event.key)) { event.preventDefault(); seekOrGoToIndex(-1) }
  else if (RESTART_KEYS.includes(event.key)) { event.preventDefault(); restartShow() }
  else if (PLAY_PAUSE_KEYS.includes(event.key)) { event.preventDefault(); togglePause() }
  else if (VOLUME_KEYS.includes(event.key)) { event.preventDefault(); scheduleVolumePoll() }
}

// Re-arms on every matching keydown rather than polling immediately, so a
// held/autorepeating key collapses into a single poll shortly after the
// last event instead of one per repeat.
function scheduleVolumePoll() {
  if (volumeSettleTimer) clearTimeout(volumeSettleTimer)
  volumeSettleTimer = setTimeout(refreshVolume, VOLUME_POLL_SETTLE_MS)
}

async function refreshStatus() {
  try {
    status.value = await api.localStatus()
    // Keeps the on-screen language current with whatever the server (or,
    // pre-pairing, the boot-yaml hint) reports — see i18n.js's setLocale().
    setLocale(status.value.language)
    // main.js's boot-time check missed it (backend not up yet) — hand a
    // fresh device over to the setup wizard now instead.
    if (status.value.setup_complete === false) {
      setSetupRequired(true)
      router.replace('/setup')
    }
  } catch {
    // Attention indicator just won't update this cycle.
  }
}

async function refreshExternalPlayback() {
  try {
    const data = await api.srtSinkPlaying()
    externalPlaybackActive.value = !!data.active
    // Rides along on this same poll (already every second) rather than
    // its own — see srt_sink.py's set_debug_overlay() — so toggling
    // Settings > Video Receiver's debug overlay takes effect within a
    // second, live, without needing to restart the stream.
    setDebugOverlay(!!data.debug_overlay)
  } catch {
    // Leave whatever was last known — a fetch hiccup shouldn't flip a
    // fullscreen external feed's slideshow-pause state on a guess.
  }
}

async function refreshVolume() {
  try {
    const data = await api.audioVolumeStatus()
    const changed = hasVolumeBaseline && (data.volume !== volume.value || data.muted !== muted.value)
    volume.value = data.volume
    muted.value = data.muted
    hasVolumeBaseline = true
    if (changed) {
      showVolumeIndicator.value = true
      if (volumeHideTimer) clearTimeout(volumeHideTimer)
      volumeHideTimer = setTimeout(() => { showVolumeIndicator.value = false }, VOLUME_INDICATOR_HOLD_MS)
    }
  } catch {
    // Leave whatever was last shown — a fetch hiccup shouldn't flicker
    // the indicator or reset the displayed level.
  }
}

onMounted(async () => {
  // The shared show state (slideshowState.js) outlives this view, so on a
  // return from Settings the playlist is already populated and the
  // playlistSignature watch never sees a change — build the first stage
  // here. (Multi-slide shows used to be rescued by the advance timer's first
  // tick; a one-slide show has no timer and sat on "Waiting for slides…".)
  if (playlist.value.length && !stages.value.length) resetStages()
  await refreshPlaylist()
  await refreshStatus()
  await refreshVolume()
  refreshTimer = setInterval(refreshPlaylist, REFRESH_INTERVAL_MS)
  statusTimer = setInterval(refreshStatus, STATUS_INTERVAL_MS)
  externalPlaybackTimer = setInterval(refreshExternalPlayback, EXTERNAL_PLAYBACK_POLL_MS)
  streamCheckTimer = setInterval(checkStreamTimeout, STREAM_CHECK_MS)
  playbackReportTimer = setInterval(reportPlayback, PLAYBACK_REPORT_MS)
  reportPlayback()
  // Capture phase: every key counts as activity, including ones the Menu
  // overlay or remoteNav.js handle and never pass on.
  window.addEventListener('keydown', noteKeyPress, true)
  window.addEventListener('keydown', onKeydown)
})

onUnmounted(() => {
  if (advanceTimer) clearTimeout(advanceTimer)
  if (refreshTimer) clearInterval(refreshTimer)
  if (statusTimer) clearInterval(statusTimer)
  if (externalPlaybackTimer) clearInterval(externalPlaybackTimer)
  if (streamCheckTimer) clearInterval(streamCheckTimer)
  if (playbackReportTimer) clearInterval(playbackReportTimer)
  window.removeEventListener('keydown', noteKeyPress, true)
  if (volumeSettleTimer) clearTimeout(volumeSettleTimer)
  if (volumeHideTimer) clearTimeout(volumeHideTimer)
  if (seekHideTimer) clearTimeout(seekHideTimer)
  clearPlayThroughFallback()
  leaveTimers.forEach(clearTimeout)
  window.removeEventListener('keydown', onKeydown)
  if (externalPlaybackActive.value) stopSrtStream()
})
</script>

<template>
  <div class="kiosk">
    <ShowFrameLayer
      v-if="frame?.media_url || frame?.youtube_url || frame?.channel"
      :key="`base:${frame.media_url || frame.youtube_url || frame.channel?.url}`"
      :frame="frame"
      layer="base"
      :suspended="paused || externalPlaybackActive"
      :halted="streamHalted"
    />
    <!-- Background music: rests while paused, while an external feed is on screen, and during a video slide that has its own sound. -->
    <FrameAudio
      v-if="frame?.audio?.tracks?.length"
      :tracks="frame.audio.tracks"
      :volume="frame.audio.volume"
      :shuffle="!!frame.audio.shuffle"
      :suspended="paused || externalPlaybackActive || (!!currentSlide?.mime_type?.startsWith('video/') && !currentSlide?.video_muted)"
    />
    <SlideStage
      v-for="stage in stages"
      :key="stage.id"
      :ref="(instance) => setStageRef(stage.id, instance)"
      :slide="stage.slide"
      :visible="stage.visible"
      :active="stage.id === activeId"
      @ready="onStageReady(stage.id)"
      @ended="onStageEnded(stage.id)"
    />
    <ShowFrameLayer
      v-if="frame && (frame.overlay_media_url || frame.widgets?.length)"
      :frame="frame"
      layer="top"
    />
    <SlideMenu
      v-if="showGrid"
      :slides="playlist"
      :title="activeShow()?.name"
      :initial-index="currentIndex"
      :active="!menuOpen && !externalPlaybackActive && !streamHalted"
      @select="playFromMenu"
    />
    <!-- A show with a background and no slides (e.g. just a live channel) shows only that. -->
    <div v-if="!stages.length && !showGrid && !(status?.paired && (frame?.media_url || frame?.youtube_url || frame?.channel || frame?.audio?.tracks?.length))" class="empty-state">
      <p v-if="status && !status.paired">{{ t('slideshow.notPaired') }}</p>
      <p v-else>{{ t('slideshow.waiting') }}</p>
    </div>
    <!-- Over the slides, which stay mounted (and loaded) underneath. -->
    <video
      v-if="externalPlaybackActive"
      ref="srtVideoEl"
      class="slide-image external"
      playsinline
    />

    <div v-if="needsAttention" class="attention-dot" :title="t('slideshow.needsAttention')" />

    <div v-if="streamHalted" class="stream-halted">
      <p class="stream-halted-title">{{ t('slideshow.streamStopped', { hours: streamTimeoutHours }) }}</p>
      <p>{{ t('slideshow.pressToContinue') }}</p>
    </div>

    <div v-if="paused" class="pause-indicator" :title="t('slideshow.paused')">
      <span class="pause-icon" />
      {{ t('slideshow.paused') }}
    </div>

    <div v-if="showSeekIndicator" class="seek-indicator">
      <span class="seek-time">{{ formatTime(seekPositionSeconds) }} / {{ formatTime(seekDurationSeconds) }}</span>
      <div class="seek-track">
        <div class="seek-fill" :style="{ width: (seekDurationSeconds ? (seekPositionSeconds / seekDurationSeconds) * 100 : 0) + '%' }" />
      </div>
    </div>

    <div v-if="showVolumeIndicator" class="volume-indicator">
      <span class="volume-icon" :class="{ muted }" />
      <div class="volume-track">
        <div class="volume-fill" :style="{ width: (muted ? 0 : volume) + '%' }" />
      </div>
      <span class="volume-value">{{ muted ? t('slideshow.muted') : `${volume}%` }}</span>
    </div>
  </div>
</template>

<style scoped>
.kiosk {
  position: fixed;
  inset: 0;
  background: #000;
  display: flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
  cursor: none;
}
.slide-image {
  width: 100%;
  height: 100%;
  object-fit: contain;
}
.slide-image.external {
  position: absolute;
  inset: 0;
  z-index: 5;
  background: #000;
}
.empty-state {
  color: var(--text-dim);
  font-size: 1.5rem;
  text-align: center;
  padding: 0 2rem;
}
.attention-dot {
  position: absolute;
  top: 1rem;
  right: 1rem;
  width: 0.75rem;
  height: 0.75rem;
  border-radius: 50%;
  background: var(--danger);
  box-shadow: 0 0 0 4px rgba(255, 107, 107, 0.25);
}
.stream-halted {
  position: absolute;
  top: 50%;
  left: 50%;
  transform: translate(-50%, -50%);
  max-width: min(40rem, 80vw);
  padding: 2rem 2.5rem;
  border-radius: 1rem;
  background: rgba(0, 0, 0, 0.75);
  color: var(--text-dim);
  font-size: 1.3rem;
  text-align: center;
  z-index: 6;
}
.stream-halted-title {
  color: #fff;
  font-size: 1.6rem;
  margin-bottom: 0.75rem;
}
.pause-indicator {
  position: absolute;
  bottom: 1.5rem;
  left: 50%;
  transform: translateX(-50%);
  display: flex;
  align-items: center;
  gap: 0.5rem;
  padding: 0.5rem 1rem;
  border-radius: 999px;
  background: rgba(0, 0, 0, 0.6);
  color: #fff;
  font-size: 1rem;
  letter-spacing: 0.02em;
}
.pause-icon {
  width: 0.9rem;
  height: 0.9rem;
  background:
    linear-gradient(#fff, #fff) 0 0 / 35% 100% no-repeat,
    linear-gradient(#fff, #fff) 100% 0 / 35% 100% no-repeat;
}
.seek-indicator {
  position: absolute;
  bottom: 4.5rem;
  left: 50%;
  transform: translateX(-50%);
  display: flex;
  align-items: center;
  gap: 0.75rem;
  padding: 0.5rem 1rem;
  border-radius: 999px;
  background: rgba(0, 0, 0, 0.6);
  color: #fff;
  font-size: 1rem;
  letter-spacing: 0.02em;
}
.seek-time {
  min-width: 7ch;
  text-align: right;
  font-variant-numeric: tabular-nums;
}
.seek-track {
  width: 12rem;
  height: 0.35rem;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.25);
  overflow: hidden;
}
.seek-fill {
  height: 100%;
  background: #fff;
  transition: width 0.1s linear;
}
.volume-indicator {
  position: absolute;
  bottom: 1.5rem;
  right: 1.5rem;
  display: flex;
  align-items: center;
  gap: 0.6rem;
  padding: 0.5rem 1rem;
  border-radius: 999px;
  background: rgba(0, 0, 0, 0.6);
  color: #fff;
  font-size: 1rem;
  letter-spacing: 0.02em;
}
.volume-icon {
  flex: none;
  width: 1rem;
  height: 1rem;
  background: #fff;
  clip-path: polygon(0% 35%, 35% 35%, 65% 5%, 65% 95%, 35% 65%, 0% 65%);
}
.volume-icon.muted {
  background: var(--danger);
}
.volume-track {
  width: 6rem;
  height: 0.35rem;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.25);
  overflow: hidden;
}
.volume-fill {
  height: 100%;
  background: #fff;
  transition: width 0.15s ease;
}
.volume-value {
  min-width: 3ch;
  text-align: right;
}
</style>
