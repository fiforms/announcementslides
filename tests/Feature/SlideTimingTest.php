<?php

namespace Tests\Feature;

use App\Models\Entity;
use App\Models\GlobalShowTemplate;
use App\Models\PlayLink;
use App\Models\Show;
use App\Models\Slide;
use App\Models\SlideAnnouncer;
use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Tests\TestCase;

/** Slide timing: a per-show delay with an optional per-slide override on the pivot. */
class SlideTimingTest extends TestCase
{
    use RefreshDatabase;

    private Entity $entity;
    private User $leader;

    protected function setUp(): void
    {
        parent::setUp();
        $this->entity = Entity::create(['name' => 'Church']);
        $this->leader = User::factory()->create();
        $this->leader->entities()->attach($this->entity->id, ['role' => 'admin']);
    }

    private function slideIn(Show $show, string $title, int $order, ?int $delay = null): Slide
    {
        $slide = Slide::create(['title' => $title, 'status' => 'published', 'uploaded_by' => $this->leader->id, 'entity_id' => $this->entity->id]);
        $slide->media()->create([
            'media_type' => 'slide', 'filename' => 'a.jpg', 'original_filename' => 'a.jpg',
            'disk_path' => 'slides/a.jpg', 'file_size' => 100, 'mime_type' => 'image/jpeg',
        ]);
        $show->slides()->attach($slide->id, ['sort_order' => $order, 'delay_seconds' => $delay]);

        return $slide;
    }

    private function q(Show $show, array $extra = []): array
    {
        return ['show' => $show->id, 'entity_id' => $this->entity->id] + $extra;
    }

    public function test_a_new_show_starts_at_the_site_default(): void
    {
        $this->assertSame((int) config('slides.slide_delay_seconds'), $this->entity->mainShow()->fresh()->delay_seconds);
    }

    public function test_a_leader_sets_the_show_delay_and_it_is_validated(): void
    {
        $show = Show::create(['entity_id' => $this->entity->id, 'name' => 'Welcome']);

        $this->actingAs($this->leader)->patch(route('shows.update', $this->q($show)), ['delay_seconds' => 30])->assertRedirect();
        $this->assertSame(30, $show->fresh()->delay_seconds);

        $this->actingAs($this->leader)->patch(route('shows.update', $this->q($show)), ['name' => 'Renamed'])->assertRedirect();
        $this->assertSame(30, $show->fresh()->delay_seconds, 'a partial patch must not reset the delay');

        foreach ([0, -5, 'abc', 99999] as $bad) {
            $this->actingAs($this->leader)->patch(route('shows.update', $this->q($show)), ['delay_seconds' => $bad])->assertSessionHasErrors('delay_seconds');
        }
        $this->assertSame(30, $show->fresh()->delay_seconds);
    }

    public function test_a_leader_sets_and_clears_one_slides_own_time(): void
    {
        $show = Show::create(['entity_id' => $this->entity->id, 'name' => 'Welcome']);
        $welcome = $this->slideIn($show, 'Welcome', 1);
        $other = $this->slideIn($show, 'Other', 2);

        $this->actingAs($this->leader)->patch(route('shows.slides.delay', $this->q($show, ['slide' => $welcome->id])), ['delay_seconds' => 60])->assertRedirect();
        $this->assertSame(60, Slide::orderedInShow($show->id)->whereKey($welcome->id)->first()->showDelaySeconds());
        $this->assertNull(Slide::orderedInShow($show->id)->whereKey($other->id)->first()->showDelaySeconds());

        $this->actingAs($this->leader)->patch(route('shows.slides.delay', $this->q($show, ['slide' => $welcome->id])), ['delay_seconds' => null])->assertRedirect();
        $this->assertNull(Slide::orderedInShow($show->id)->whereKey($welcome->id)->first()->showDelaySeconds());

        $this->actingAs($this->leader)->patch(route('shows.slides.delay', $this->q($show, ['slide' => $welcome->id])), ['delay_seconds' => 0])->assertSessionHasErrors('delay_seconds');
    }

    public function test_a_slides_time_is_per_show_and_only_leaders_of_that_show_can_set_it(): void
    {
        $a = Show::create(['entity_id' => $this->entity->id, 'name' => 'A']);
        $b = Show::create(['entity_id' => $this->entity->id, 'name' => 'B']);
        $slide = $this->slideIn($a, 'Shared', 1, 45);
        $b->slides()->attach($slide->id, ['sort_order' => 1]);

        $this->assertSame(45, Slide::orderedInShow($a->id)->first()->showDelaySeconds());
        $this->assertNull(Slide::orderedInShow($b->id)->first()->showDelaySeconds());

        $this->patch(route('shows.slides.delay', $this->q($a, ['slide' => $slide->id])), ['delay_seconds' => 5])->assertRedirect(route('login'));
        $stranger = User::factory()->create();
        $this->actingAs($stranger)->patch(route('shows.slides.delay', $this->q($a, ['slide' => $slide->id])), ['delay_seconds' => 5])->assertForbidden();

        $notInShow = Slide::create(['title' => 'Elsewhere', 'status' => 'published', 'uploaded_by' => $this->leader->id]);
        $this->actingAs($this->leader)->patch(route('shows.slides.delay', $this->q($a, ['slide' => $notInShow->id])), ['delay_seconds' => 5])->assertNotFound();
    }

    public function test_the_shared_link_player_uses_the_shows_delay_and_slide_overrides(): void
    {
        $show = Show::create(['entity_id' => $this->entity->id, 'name' => 'Welcome', 'delay_seconds' => 10]);
        $this->slideIn($show, 'Welcome', 1, 60);
        $this->slideIn($show, 'Announcement', 2);
        $link = PlayLink::create(['entity_id' => $this->entity->id, 'show_id' => $show->id, 'title' => 'TV']);

        $this->get(route('play.show', $link->token))->assertInertia(fn ($page) => $page
            ->where('delaySeconds', 10)
            ->where('slides.0.delay_seconds', 60)
            ->where('slides.1.delay_seconds', null));

        $show->update(['delay_seconds' => 25]);
        $this->getJson(route('play.slides', $link->token))->assertJsonPath('delaySeconds', 25);
    }

    public function test_the_web_slideshow_page_carries_the_selected_shows_timing(): void
    {
        $show = Show::create(['entity_id' => $this->entity->id, 'name' => 'Welcome', 'delay_seconds' => 15]);
        $this->slideIn($show, 'Welcome', 1, 60);

        $this->actingAs($this->leader)->get(route('slides.index', ['entity_id' => $this->entity->id, 'show' => $show->token]))
            ->assertInertia(fn ($page) => $page->where('delaySeconds', 15)->where('slides.0.delay_seconds', 60));
    }

    public function test_the_device_sync_sends_show_and_slide_timing(): void
    {
        $show = Show::create(['entity_id' => $this->entity->id, 'name' => 'Welcome', 'delay_seconds' => 10]);
        $this->slideIn($show, 'Welcome', 1, 60);
        $this->slideIn($show, 'Announcement', 2);

        $device = SlideAnnouncer::create(['entity_id' => $this->entity->id, 'name' => 'Lobby', 'settings' => ['interval_seconds' => 99]]);
        $this->app['auth']->forgetGuards();
        $body = $this->withToken($device->createToken('device')->plainTextToken)
            ->getJson('/api/slide-announcers/shows')->assertOk()->json();

        $synced = collect($body['shows'])->firstWhere('name', 'Welcome');
        $this->assertSame(10, $synced['delay_seconds']);
        $this->assertSame([60, null], array_column($synced['slides'], 'delay_seconds'));
        $this->assertSame($this->entity->mainShow()->delay_seconds, $body['settings']['interval_seconds'], 'older kiosks follow the Main Show');
    }

    public function test_a_promos_delay_follows_to_copies_unless_a_leader_changed_theirs(): void
    {
        $template = GlobalShowTemplate::create(['name' => 'Series', 'delay_seconds' => 12]);
        $copies = collect(['A', 'B'])->map(fn ($n) => Show::create([
            'entity_id' => Entity::create(['name' => $n])->id, 'global_template_id' => $template->id, 'name' => $template->name, 'delay_seconds' => 12,
        ]));
        $copies[1]->update(['delay_seconds' => 40]);
        $admin = User::factory()->create(['role' => 'admin']);

        $this->actingAs($admin)->patch(route('admin.playlists.update', $template), ['delay_seconds' => 20])->assertRedirect();

        $this->assertSame(20, $template->fresh()->delay_seconds);
        $this->assertSame(20, $copies[0]->fresh()->delay_seconds);
        $this->assertSame(40, $copies[1]->fresh()->delay_seconds);
        $this->assertSame('Series', $template->fresh()->name);
    }

    public function test_the_profile_no_longer_has_a_slide_delay(): void
    {
        $this->actingAs($this->leader)->get(route('profile.edit'))
            ->assertInertia(fn ($page) => $page->missing('slideDelaySeconds'));

        $this->actingAs($this->leader)->patch(route('profile.settings.update'), ['slide_delay_seconds' => 30]);
        $this->assertNull($this->leader->setting('slide_delay_seconds'));
    }
}
