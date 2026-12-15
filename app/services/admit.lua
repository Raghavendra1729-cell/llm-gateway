-- KEYS: request bucket, token bucket, budget counter (full key with the day), user bucket
-- ARGV: rpm, tpm, daily tokens, estimate, user rpm (0 when there is no user limit)
-- The day in the budget key comes from the app clock, the buckets from Redis TIME; around
-- midnight a request may be counted on the day the app clock still shows.
local rpm, tpm, daily = tonumber(ARGV[1]), tonumber(ARGV[2]), tonumber(ARGV[3])
local estimate, user_rpm = tonumber(ARGV[4]), tonumber(ARGV[5])
local rpm_rate, tpm_rate, user_rate = rpm / 60000, tpm / 60000, user_rpm / 60000

local used = redis.call('GET', KEYS[3])
if not used then return {1, 0, 0} end
used = tonumber(used)

local req = level(KEYS[1], rpm, rpm_rate, now)
if req < 1 then return {2, wait(1 - req, rpm_rate), 0} end
local user = 1
if user_rpm > 0 then
  user = level(KEYS[4], user_rpm, user_rate, now)
  if user < 1 then return {4, wait(1 - user, user_rate), 0} end
end
local tok = level(KEYS[2], tpm, tpm_rate, now)
if tok < estimate then return {3, wait(estimate - tok, tpm_rate), 0} end
if used + estimate > daily then return {5, 86400 - sec % 86400, 0} end

save(KEYS[1], req - 1, rpm, rpm_rate, now)
if user_rpm > 0 then save(KEYS[4], user - 1, user_rpm, user_rate, now) end
save(KEYS[2], tok - estimate, tpm, tpm_rate, now)
redis.call('INCRBY', KEYS[3], estimate)
return {0, math.floor(req - 1), math.floor(tok - estimate)}
