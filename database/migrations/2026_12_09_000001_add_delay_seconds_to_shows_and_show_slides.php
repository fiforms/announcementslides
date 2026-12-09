<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Schema;

/**
 * Slide timing moves from the viewer (a per-user "slide delay"), the device
 * (`settings.interval_seconds`) and the shared play link (`delay_seconds`) to
 * the show itself:
 *
 *  - `shows.delay_seconds`: seconds each slide holds before advancing. A
 *    promo's value lives on its template and is copied to each site's show.
 *  - `show_slides.delay_seconds`: optional per-slide override within one show
 *    (null = use the show's delay). It is on the pivot, not the slide, so a
 *    shared/global slide can be timed differently by each church and in each
 *    of its shows.
 *
 * Existing screens keep their pace: each entity's shows take the interval its
 * first Slide Announcer used, else its first play link's delay, else the site
 * default.
 */
return new class extends Migration
{
    public function up(): void
    {
        $default = (int) config('slides.slide_delay_seconds', 12);

        foreach (['shows', 'global_show_templates'] as $tableName) {
            Schema::table($tableName, function (Blueprint $table) use ($default) {
                $table->unsignedSmallInteger('delay_seconds')->default($default);
            });
        }

        Schema::table('show_slides', function (Blueprint $table) {
            $table->unsignedSmallInteger('delay_seconds')->nullable();
        });

        $this->backfill($default);

        Schema::table('play_links', function (Blueprint $table) {
            $table->dropColumn('delay_seconds');
        });
    }

    public function down(): void
    {
        Schema::table('play_links', function (Blueprint $table) {
            $table->unsignedSmallInteger('delay_seconds')->default((int) config('slides.slide_delay_seconds', 12));
        });

        Schema::table('show_slides', fn (Blueprint $table) => $table->dropColumn('delay_seconds'));

        foreach (['shows', 'global_show_templates'] as $tableName) {
            Schema::table($tableName, fn (Blueprint $table) => $table->dropColumn('delay_seconds'));
        }
    }

    private function backfill(int $default): void
    {
        $perEntity = [];

        // Play links first, so a device's interval (the stronger signal of how
        // the church wants its screen paced) overwrites it below.
        foreach (DB::table('play_links')->orderByDesc('id')->get(['entity_id', 'delay_seconds']) as $link) {
            $perEntity[$link->entity_id] = (int) $link->delay_seconds;
        }

        foreach (DB::table('slide_announcers')->orderByDesc('id')->get(['entity_id', 'settings']) as $device) {
            $settings = is_string($device->settings) ? json_decode($device->settings, true) : $device->settings;
            $seconds = is_array($settings) ? ($settings['interval_seconds'] ?? null) : null;
            if ($device->entity_id && is_numeric($seconds) && $seconds >= 1) {
                $perEntity[$device->entity_id] = (int) $seconds;
            }
        }

        foreach ($perEntity as $entityId => $seconds) {
            $seconds = max(1, min(600, $seconds));
            if ($seconds !== $default) {
                DB::table('shows')->where('entity_id', $entityId)->update(['delay_seconds' => $seconds]);
            }
        }
    }
};
