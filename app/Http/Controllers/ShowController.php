<?php

namespace App\Http\Controllers;

use App\Http\Controllers\Concerns\AuthorizesEntityAccess;
use App\Http\Controllers\Concerns\ManagesSlideMedia;
use App\Jobs\GenerateThumbnail;
use App\Models\Entity;
use App\Models\Language;
use App\Models\LibraryItem;
use App\Models\Show;
use App\Models\Slide;
use App\Models\SlideMedia;
use App\Services\LibrarySlides;
use App\Support\NearbyEntities;
use App\Support\SortZones;
use App\Models\LiveChannel;
use App\Support\LiveChannelSource;
use App\Support\YoutubeSource;
use Illuminate\Http\RedirectResponse;
use Illuminate\Http\Request;
use Illuminate\Support\Collection;
use Illuminate\Http\JsonResponse;
use Illuminate\Validation\Rule;
use Illuminate\Support\Facades\Storage;
use Illuminate\Validation\ValidationException;
use Inertia\Inertia;
use Inertia\Response;

class ShowController extends Controller
{
    use AuthorizesEntityAccess;
    use ManagesSlideMedia;

    public function index(Request $request): Response|RedirectResponse
    {
        $entityId = $this->authorizedEntityId($request, requireAdmin: false);
        if ($redirect = $this->redirectToEntityUrl($request, 'shows.index', $entityId)) {
            return $redirect;
        }

        $entity = Entity::findOrFail($entityId);
        $entity->mainShow();

        $shows = Show::where('entity_id', $entityId)->orderByDesc('is_main')->orderBy('name')->get();
        $mainShow = $shows->firstWhere('is_main', true);
        $selectedShowId = (int) ($request->query('show_id') ?: $mainShow->id);
        $selectedShow = $shows->firstWhere('id', $selectedShowId) ?? $mainShow;

        $showSlides = Slide::with(['primaryMedia', 'overlayMedia', 'media', 'uploader'])
            ->orderedInShow($selectedShow->id)
            ->get();

        $unusedSlides = $this->unusedSlidesQuery($entity, $selectedShow, $shows->pluck('id'))->get();

        $isAdmin = $request->user()->isAdmin() || $request->user()->isEntityAdmin($entityId);
        $languages = Language::orderBy('name')->get(['id', 'abbreviation', 'name', 'native_name']);

        return Inertia::render('Shows/Manage', [
            'entity' => ['id' => $entity->id, 'name' => $entity->name],
            'shows' => $shows->map(fn ($s) => [
                'id' => $s->id, 'name' => $s->name, 'is_main' => $s->is_main,
                'auto_fill_global' => $s->auto_fill_global, 'auto_fill_nearby' => $s->auto_fill_nearby, 'play_mode' => $s->play_mode,
                'delay_seconds' => $s->delay_seconds,
            ]),
            'selectedShowId' => $selectedShow->id,
            'frame' => [
                'id' => $selectedShow->id,
                'media' => $this->mediaResource($selectedShow->load('media')),
                'youtube' => YoutubeSource::describe($selectedShow->frame_youtube),
                'channel' => $selectedShow->frame_channel_id ? [
                    'id' => $selectedShow->frame_channel_id,
                    'muted' => $selectedShow->frame_channel_muted,
                ] : null,
                'audio' => [
                    'tracks' => $selectedShow->audioItems->map(fn (LibraryItem $i) => [
                        'id' => $i->id, 'title' => $i->title, 'duration_seconds' => $i->duration_seconds, 'file_url' => $i->file_url,
                    ])->values(),
                    'volume' => (int) $selectedShow->frame_audio_volume,
                    'shuffle' => (bool) $selectedShow->frame_audio_shuffle,
                ],
            ],
            'libraryAudio' => $isAdmin ? LibraryItem::audio()->ready()->orderBy('title')->get()->map(fn (LibraryItem $i) => [
                'id' => $i->id, 'title' => $i->title, 'duration_seconds' => $i->duration_seconds,
            ])->values() : [],
            'liveChannels' => LiveChannel::orderBy('name')->get()->map(fn (LiveChannel $c) => [
                'id' => $c->id,
                'name' => $c->name,
                'provider_label' => LiveChannelSource::label($c->provider),
                'supports_mute' => $c->supportsMute(),
            ]),
            'showSlides' => $showSlides->map(fn ($s) => $this->slideResource($s, $selectedShow->is_main)),
            'unusedSlides' => $unusedSlides->map(fn ($s) => $this->slideResource($s)),
            'isAdmin' => $isAdmin,
            'languages' => $languages,
            'mediaTypes' => $this->mediaTypesForFrontend(),
        ]);
    }

    public function store(Request $request)
    {
        $entityId = $this->authorizedEntityId($request);

        $request->validate([
            'name' => 'required|string|max:255',
            'auto_fill_global' => 'boolean',
            'auto_fill_nearby' => 'boolean',
        ]);

        $show = Show::create([
            'entity_id' => $entityId,
            'name' => $request->name,
            'is_main' => false,
            'auto_fill_global' => $request->boolean('auto_fill_global'),
            'auto_fill_nearby' => $request->boolean('auto_fill_nearby'),
            'created_by' => $request->user()->id,
        ]);

        if ($show->auto_fill_global || $show->auto_fill_nearby) {
            $show->syncAutoFillFromCandidates();
        }

        return redirect()->route('shows.index', ['entity_id' => $entityId, 'show_id' => $show->id])
            ->with('success', 'Show created.');
    }

    public function update(Request $request, Show $show)
    {
        $entityId = $this->authorizedEntityId($request);
        abort_unless($show->entity_id === $entityId, 404);

        $request->validate([
            'name' => 'sometimes|required|string|max:255',
            'auto_fill_global' => 'sometimes|boolean',
            'auto_fill_nearby' => 'sometimes|boolean',
            'play_mode' => ['sometimes', Rule::in(Show::PLAY_MODES)],
            'delay_seconds' => ['sometimes', 'integer', 'min:'.Show::MIN_DELAY_SECONDS, 'max:'.Show::MAX_DELAY_SECONDS],
        ]);

        // Each field is a true partial patch: only touch it if the request
        // actually included the key, so e.g. changing just the language
        // doesn't silently reset the auto-fill flags (or vice versa).
        // Main's whole purpose is auto-receiving global content by default —
        // "add global slides" can't be
        // turned off for it. "Add nearby slides" stays freely toggleable.
        $newAutoFillGlobal = $show->is_main
            ? true
            : ($request->has('auto_fill_global') ? $request->boolean('auto_fill_global') : $show->auto_fill_global);
        $newAutoFillNearby = $request->has('auto_fill_nearby')
            ? $request->boolean('auto_fill_nearby')
            : $show->auto_fill_nearby;

        $needsResync = ($newAutoFillGlobal && $newAutoFillGlobal !== $show->auto_fill_global)
            || ($newAutoFillNearby && $newAutoFillNearby !== $show->auto_fill_nearby);

        $attrs = [
            'auto_fill_global' => $newAutoFillGlobal,
            'auto_fill_nearby' => $newAutoFillNearby,
        ];
        if ($request->filled('name')) {
            $attrs['name'] = $request->input('name');
        }
        // The main show is the default rotation, never a pick-one menu.
        if ($request->filled('play_mode') && !$show->is_main) {
            $attrs['play_mode'] = $request->input('play_mode');
        }
        if ($request->filled('delay_seconds')) {
            $attrs['delay_seconds'] = (int) $request->input('delay_seconds');
        }
        $show->update($attrs);

        if ($needsResync) {
            $show->syncAutoFillFromCandidates();
        }

        return back()->with('success', 'Show updated.');
    }

    public function destroy(Request $request, Show $show)
    {
        $entityId = $this->authorizedEntityId($request);
        abort_unless($show->entity_id === $entityId, 404);
        abort_if($show->is_main, 422, "The main show can't be deleted.");

        // The show's frame files go with it.
        $show->media->each(function (SlideMedia $m) {
            $m->deleteFiles();
            $m->delete();
        });
        $show->delete();

        return redirect()->route('shows.index', ['entity_id' => $entityId])->with('success', 'Show deleted.');
    }

    // ── The show's frame: base image/video and overlay ─────────────────────

    /** The frame overlay for the overlay editor (same payload as a slide's). */
    public function showOverlay(Request $request, Show $show): JsonResponse
    {
        abort_unless($show->entity_id === $this->authorizedEntityId($request), 404);

        return $this->showOverlayForSlide($show);
    }

    public function saveOverlay(Request $request, Show $show)
    {
        abort_unless($show->entity_id === $this->authorizedEntityId($request), 404);

        $this->saveOverlayForSlide($request, $show);

        return back()->with('success', 'Show overlay saved.');
    }

    /**
     * Attaches the show's background (image or video), uploaded through the
     * chunk endpoint like a slide's extra media. One per show: it replaces
     * the previous one.
     */
    public function storeMedia(Request $request, Show $show)
    {
        abort_unless($show->entity_id === $this->authorizedEntityId($request), 404);

        $request->validate([
            'filename'          => ['required', 'string', 'regex:/^[0-9a-f\-]{36}\.[a-z0-9]+$/'],
            'disk_path'         => ['required', 'string', 'regex:/^slides\/[0-9a-f\-]{36}\.[a-z0-9]+$/'],
            'original_filename' => 'required|string|max:255',
            'file_size'         => 'required|integer|min:0',
            'mime_type'         => ['required', 'string', Rule::in(config('slides.show_media_types.show-base.mimes'))],
        ]);

        $disk = Storage::disk('public');
        abort_unless($disk->exists($request->disk_path), 422, 'Assembled file not found.');

        // An uploaded background replaces a YouTube or live-channel one, and vice versa.
        $show->update(['frame_youtube' => null, 'frame_channel_id' => null]);

        $old = $show->media()->where('media_type', 'show-base')->get();
        $media = $show->media()->create([
            'media_type'        => 'show-base',
            'filename'          => $request->filename,
            'original_filename' => $request->original_filename,
            'disk_path'         => $request->disk_path,
            'file_size'         => (int) $request->file_size,
            'mime_type'         => $request->mime_type,
        ]);
        $old->each(function (SlideMedia $m) {
            $m->deleteFiles();
            $m->delete();
        });

        GenerateThumbnail::dispatch($media);

        return back()->with('success', 'Show background saved.');
    }

    /**
     * Uses a library background (see LibrarySlides) as the show's background,
     * replacing the current one (an upload, YouTube video or live channel).
     */
    public function attachLibraryBackground(Request $request, Show $show, LibrarySlides $library)
    {
        abort_unless($show->entity_id === $this->authorizedEntityId($request), 404);

        $data = $request->validate(['library_item_id' => 'required|integer|exists:library_items,id']);
        $item = LibraryItem::backgrounds()->ready()->find($data['library_item_id']);
        abort_unless($item, 422, 'That library item is not available.');

        $show->update(['frame_youtube' => null, 'frame_channel_id' => null]);
        $library->attachBackground($show, $item, replace: true);

        return back()->with('success', 'Show background saved.');
    }

    /**
     * Sets (or, with an empty `url`, clears) a YouTube video or playlist as
     * the show's background. Only the parsed ids are kept; it replaces any
     * uploaded background.
     */
    public function saveYoutube(Request $request, Show $show)
    {
        abort_unless($show->entity_id === $this->authorizedEntityId($request), 404);

        $request->validate(['url' => 'nullable|string|max:500', 'muted' => 'boolean']);

        if (!filled($request->input('url'))) {
            $show->update(['frame_youtube' => null]);

            return back()->with('success', 'Removed.');
        }

        $source = YoutubeSource::parse($request->input('url'));
        if (!$source) {
            throw ValidationException::withMessages(['url' => 'That is not a YouTube video or playlist link.']);
        }

        $show->media()->where('media_type', 'show-base')->get()->each(function (SlideMedia $m) {
            $m->deleteFiles();
            $m->delete();
        });
        $show->update([
            'frame_youtube' => $source + ['muted' => $request->boolean('muted')],
            'frame_channel_id' => null,
        ]);

        return back()->with('success', 'Show background saved.');
    }

    /**
     * Sets (or, with an empty `channel_id`, clears) a live channel from the
     * admin-curated catalog as the show's background. It replaces any
     * uploaded or YouTube background.
     */
    public function saveChannel(Request $request, Show $show)
    {
        abort_unless($show->entity_id === $this->authorizedEntityId($request), 404);

        $request->validate([
            'channel_id' => 'nullable|integer|exists:live_channels,id',
            'muted' => 'boolean',
        ]);

        if (!$request->filled('channel_id')) {
            $show->update(['frame_channel_id' => null, 'frame_channel_muted' => false]);

            return back()->with('success', 'Removed.');
        }

        $show->media()->where('media_type', 'show-base')->get()->each(function (SlideMedia $m) {
            $m->deleteFiles();
            $m->delete();
        });
        $show->update([
            'frame_youtube' => null,
            'frame_channel_id' => (int) $request->input('channel_id'),
            'frame_channel_muted' => $request->boolean('muted'),
        ]);

        return back()->with('success', 'Show background saved.');
    }

    /**
     * Sets the show's background music: `library_item_ids`, an ordered list of
     * library audio items (empty clears it). The players play them in order
     * and loop; a single track simply repeats. `volume` and `shuffle` are saved on
     * their own when no list is sent. Independent of the background.
     */
    public function saveAudio(Request $request, Show $show)
    {
        abort_unless($show->entity_id === $this->authorizedEntityId($request), 404);

        $data = $request->validate([
            'library_item_ids'   => 'nullable|array|max:50',
            'library_item_ids.*' => 'integer|distinct|exists:library_items,id',
            'volume'             => 'nullable|integer|min:0|max:100',
            'shuffle'            => 'nullable|boolean',
        ]);

        if (($data['volume'] ?? null) !== null) {
            $show->update(['frame_audio_volume' => $data['volume']]);
        }

        if (($data['shuffle'] ?? null) !== null) {
            $show->update(['frame_audio_shuffle' => (bool) $data['shuffle']]);
        }

        if (array_key_exists('library_item_ids', $data)) {
            $ids = array_values($data['library_item_ids'] ?? []);
            $available = LibraryItem::audio()->ready()->whereIn('id', $ids)->pluck('id')->all();
            abort_unless(count($available) === count($ids), 422, 'That library item is not available.');

            $show->audioItems()->sync(collect($ids)->mapWithKeys(fn ($id, $i) => [$id => ['sort_order' => $i]])->all());

            return back()->with('success', $ids ? 'Background music saved.' : 'Removed.');
        }

        return back()->with('success', 'Background music saved.');
    }

    public function destroyMedia(Request $request, Show $show, SlideMedia $media)
    {
        abort_unless($show->entity_id === $this->authorizedEntityId($request), 404);
        abort_unless($media->show_id === $show->id, 404);

        $media->deleteFiles();
        $media->delete();

        return back()->with('success', 'Removed.');
    }

    public function attach(Request $request, Show $show)
    {
        $entityId = $this->authorizedEntityId($request);
        abort_unless($show->entity_id === $entityId, 404);

        $request->validate([
            'slide_id' => 'required|integer|exists:slides,id',
            'zone' => ['nullable', Rule::in(SortZones::leaderZones())],
        ]);

        $entity = Entity::findOrFail($entityId);
        $radius = (float) config('slides.nearby_radius_miles');
        $nearbyIds = NearbyEntities::within($entity, $radius);

        $visible = Slide::where('id', $request->slide_id)
            ->where(function ($q) use ($entityId, $nearbyIds) {
                $q->whereNull('entity_id')->orWhere('entity_id', $entityId);
                if (!empty($nearbyIds)) {
                    $q->orWhere(fn ($n) => $n->whereIn('entity_id', $nearbyIds)->shareNearby());
                }
            })
            ->exists();

        abort_unless($visible, 404);

        $zone = $request->input('zone', SortZones::LEADER_LATE);
        $show->slides()->syncWithoutDetaching([
            $request->slide_id => ['sort_order' => static::nextSortOrderInZone($show, $zone), 'auto_added' => false],
        ]);

        return back()->with('success', 'Slide added to show.');
    }

    /**
     * The sort_order for appending one more slide to the end of $zone within
     * $show — the zone's own start if it's currently empty, otherwise one
     * past its current max (clamped to the zone's end, which in practice is
     * never reached since a zone holds RANGE_SIZE possible positions).
     */
    public static function nextSortOrderInZone(Show $show, string $zone): int
    {
        [$start, $end] = SortZones::bounds($zone);
        $max = $show->slides()->wherePivotBetween('sort_order', [$start, $end])->max('show_slides.sort_order');

        return $max === null ? $start : min((int) $max + 1, $end);
    }

    public function detach(Request $request, Show $show, Slide $slide)
    {
        $entityId = $this->authorizedEntityId($request);
        abort_unless($show->entity_id === $entityId, 404);
        abort_if(
            $show->is_main && $slide->isLockedInShows(),
            422,
            "This slide is required by the administrator and can't be removed from the show."
        );

        $show->slides()->detach($slide->id);

        return back()->with('success', 'Slide removed from show.');
    }

    /**
     * Set (or clear, with null) one slide's own time within this show,
     * overriding the show's delay — e.g. a 60-second welcome ahead of
     * 10-second announcements. It lives on the pivot, so it applies to any
     * slide in the show (global ones included) and to this show only.
     */
    public function setSlideDelay(Request $request, Show $show, Slide $slide)
    {
        $entityId = $this->authorizedEntityId($request);
        abort_unless($show->entity_id === $entityId, 404);
        abort_unless($show->slides()->whereKey($slide->id)->exists(), 404);

        $data = $request->validate([
            'delay_seconds' => ['nullable', 'integer', 'min:'.Show::MIN_DELAY_SECONDS, 'max:'.Show::MAX_DELAY_SECONDS],
        ]);

        $show->slides()->updateExistingPivot($slide->id, ['delay_seconds' => $data['delay_seconds'] ?? null]);

        return back();
    }

    /**
     * Bulk-detach every slide in this show that's currently expired — the
     * one-click cleanup for the show editor's collapsible "expired" pane.
     * Expiry never detaches a slide on its own (it's a query-time filter
     * everywhere else), so this is the explicit action that actually removes
     * the pivot rows once someone decides they're done sitting there.
     */
    public function detachExpired(Request $request, Show $show)
    {
        $entityId = $this->authorizedEntityId($request);
        abort_unless($show->entity_id === $entityId, 404);

        $expiredIds = $show->slides()->archived()->pluck('slides.id');
        $show->slides()->detach($expiredIds);

        return back()->with('success', 'Expired slides removed from show.');
    }

    public function reorder(Request $request, Show $show)
    {
        $entityId = $this->authorizedEntityId($request);
        abort_unless($show->entity_id === $entityId, 404);

        $request->validate([
            'zones' => 'required|array',
            'zones.*' => 'array',
            'zones.*.*' => 'integer|exists:slides,id',
        ]);

        static::persistLeaderOrder($show, $request->input('zones'));

        return response()->json(['success' => true]);
    }

    /**
     * Given ordered slide-id arrays keyed by leader zone (leader_early,
     * leader_mid, leader_late), rewrite each listed slide's pivot sort_order
     * to its position within that zone and mark it manually placed
     * (auto_added = false) — including a slide that was previously sitting
     * in the global/nearby zone, since a leader dragging it into a leader
     * zone *is* the manual override (see SortZones docblock). A slide not
     * present in any of the three arrays is left untouched.
     */
    public static function persistLeaderOrder(Show $show, array $zones): void
    {
        $sync = [];
        foreach (SortZones::leaderZones() as $zone) {
            [$start] = SortZones::bounds($zone);
            foreach (($zones[$zone] ?? []) as $index => $slideId) {
                $sync[$slideId] = ['sort_order' => $start + $index, 'auto_added' => false];
            }
        }

        $show->slides()->syncWithoutDetaching($sync);
    }

    /**
     * Slides visible to this entity (its own, nearby-shared, or global) that
     * aren't currently linked into $selectedShow — the "This Show" scope in
     * Shows/Manage.vue's radio toggle. Each result also carries whether it's
     * linked into some *other* show of this entity, so the client can narrow
     * that down further to "All Shows" (linked into nothing at all) purely
     * client-side, the same way it already does its temporary language
     * filter, without a second round trip.
     */
    private function unusedSlidesQuery(Entity $entity, Show $selectedShow, Collection $entityShowIds)
    {
        $radius = (float) config('slides.nearby_radius_miles');
        $nearbyIds = NearbyEntities::within($entity, $radius);
        $otherShowIds = $entityShowIds->reject(fn ($id) => $id === $selectedShow->id)->values();

        return Slide::with(['primaryMedia', 'overlayMedia', 'media', 'uploader'])
            ->current()
            ->where(function ($q) use ($entity, $nearbyIds) {
                $q->whereNull('entity_id')->orWhere('entity_id', $entity->id);
                if (!empty($nearbyIds)) {
                    $q->orWhere(fn ($n) => $n->whereIn('entity_id', $nearbyIds)->shareNearby());
                }
            })
            ->whereDoesntHave('shows', fn ($q) => $q->where('shows.id', $selectedShow->id))
            ->withExists(['shows as linked_elsewhere' => fn ($q) => $q->whereIn('shows.id', $otherShowIds)]);
    }

    private function slideResource(Slide $slide, bool $showLocks = false): array
    {
        return [
            'id' => $slide->id,
            'token' => $slide->token,
            'title' => $slide->title,
            'notes' => $slide->notes,
            'text_description' => $slide->text_description,
            'link' => $slide->link,
            'canonical_url' => route('slides.show', $slide),
            'video_playback_mode' => $slide->video_playback_mode,
            'entity_id' => $slide->entity_id,
            'language_id' => $slide->language_id,
            'mime_type' => $slide->mime_type,
            'video_muted' => $slide->video_muted,
            'file_url' => $slide->file_url,
            'thumbnail_url' => $slide->thumbnail_url,
            'overlay_url' => $slide->overlay_url,
            'overlay_mime_type' => $slide->overlay_mime_type,
            'overlay_widgets' => $slide->overlay_widgets,
            'status' => $slide->status,
            'share_nearby' => $slide->share_nearby,
            'locked' => $showLocks && $slide->isLockedInShows(),
            'publish_at' => $slide->publish_at?->toIso8601String(),
            'expires_at' => $slide->expires_at?->toIso8601String(),
            'uploader' => $slide->uploader?->only('id', 'name'),
            'validation_issues' => $slide->validation_issues,
            'media' => $this->mediaResource($slide),
            // Own time within this show; null = the show's delay.
            'delay_seconds' => $slide->showDelaySeconds(),
            'zone' => isset($slide->show_sort_order) ? SortZones::zoneFor((int) $slide->show_sort_order) : null,
            'linked_elsewhere' => (bool) ($slide->linked_elsewhere ?? false),
        ];
    }
}
