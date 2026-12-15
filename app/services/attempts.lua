-- KEYS: attempt bucket
-- ARGV: capacity, refill per minute, cost (1 reserves an attempt, -1 gives one back)
-- Returns 0 when done, or the seconds to wait when there is no attempt left to reserve.
local capacity, per_minute, cost = tonumber(ARGV[1]), tonumber(ARGV[2]), tonumber(ARGV[3])
local rate = per_minute / 60000
local left = level(KEYS[1], capacity, rate, now)
if cost > 0 and left < cost then return wait(cost - left, rate) end
save(KEYS[1], math.min(capacity, left - cost), capacity, rate, now)
return 0
