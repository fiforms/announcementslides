<?php

namespace App\Models;

use Illuminate\Database\Eloquent\Builder;
use Illuminate\Database\Eloquent\Model;
use Illuminate\Database\Eloquent\Relations\BelongsTo;

class SlideAnnouncerPairingCode extends Model
{
    protected $fillable = [
        'code',
        'entity_id',
        'created_by',
        'expires_at',
        'used_at',
        'slide_announcer_id',
    ];

    protected $casts = [
        'expires_at' => 'datetime',
        'used_at' => 'datetime',
    ];

    public function entity(): BelongsTo
    {
        return $this->belongsTo(Entity::class);
    }

    public function creator(): BelongsTo
    {
        return $this->belongsTo(User::class, 'created_by');
    }

    public function slideAnnouncer(): BelongsTo
    {
        return $this->belongsTo(SlideAnnouncer::class);
    }

    public function scopeUnused(Builder $query): Builder
    {
        return $query->whereNull('used_at');
    }

    public function scopeUnexpired(Builder $query): Builder
    {
        return $query->where('expires_at', '>', now());
    }

    /** Mint a fresh unused 6-digit code for $entity, valid for the configured TTL. */
    public static function issue(Entity $entity, User $creator): self
    {
        do {
            $code = (string) random_int(100000, 999999);
        } while (static::where('code', $code)->unused()->unexpired()->exists());

        return static::create([
            'code' => $code,
            'entity_id' => $entity->id,
            'created_by' => $creator->id,
            'expires_at' => now()->addMinutes(config('slide_announcer.pairing_code_ttl_minutes')),
        ]);
    }

    public function isUsable(): bool
    {
        return $this->used_at === null && $this->expires_at->isFuture();
    }
}
