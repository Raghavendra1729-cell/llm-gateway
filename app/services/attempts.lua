-- KEYS: attempt bucket
-- ARGV: capacity, refill per minute, cost (0 only asks whether an attempt is allowed)
-- Returns 0 when an attempt is allowed (and charges the cost), else the seconds to wait.
local capacity, per_minute, cost = tonumber(ARGV[1]), tonumber(ARGV[2]), tonumber(ARGV[3])
local rate = per_minute / 60000
local left = level(KEYS[1], capacity, rate, now)
if left < 1 then return wait(1 - left, rate) end
if cost > 0 then save(KEYS[1], left - cost, capacity, rate, now) end
return 0
