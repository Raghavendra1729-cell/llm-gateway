-- KEYS: attempt bucket
-- ARGV: capacity, refill per minute
-- Charges one attempt and returns 0, or returns the seconds to wait when none is left.
local capacity, per_minute = tonumber(ARGV[1]), tonumber(ARGV[2])
local rate = per_minute / 60000
local left = level(KEYS[1], capacity, rate, now)
if left < 1 then return wait(1 - left, rate) end
save(KEYS[1], left - 1, capacity, rate, now)
return 0
