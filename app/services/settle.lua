-- KEYS: token bucket, budget counter, request bucket, user bucket
-- ARGV: actual minus estimate, tpm, refund flag (1 gives back the request), rpm, user rpm (0 when none)
local diff, tpm = tonumber(ARGV[1]), tonumber(ARGV[2])
local rate = tpm / 60000

local t = redis.call('TIME')
local now = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)

local function give_back(key, capacity)
  local v = redis.call('HMGET', key, 'tokens', 'ts')
  local level = tonumber(v[1])
  if level == nil then return end
  local rate = capacity / 60000
  level = math.min(capacity, level + math.max(0, now - tonumber(v[2])) * rate + 1)
  redis.call('HSET', key, 'tokens', level, 'ts', now)
  redis.call('PEXPIRE', key, 60000 + math.ceil((capacity - level) / rate))
end

if ARGV[3] == '1' then
  give_back(KEYS[3], tonumber(ARGV[4]))
  if tonumber(ARGV[5]) > 0 then give_back(KEYS[4], tonumber(ARGV[5])) end
end

local v = redis.call('HMGET', KEYS[1], 'tokens', 'ts')
local tokens = tonumber(v[1])
if tokens == nil then
  tokens = tpm
else
  tokens = math.min(tpm, tokens + math.max(0, now - tonumber(v[2])) * rate)
end
tokens = math.min(tpm, tokens - diff)

redis.call('HSET', KEYS[1], 'tokens', tokens, 'ts', now)
redis.call('PEXPIRE', KEYS[1], 60000 + math.ceil((tpm - tokens) / rate))
if redis.call('EXISTS', KEYS[2]) == 1 then
  if redis.call('INCRBY', KEYS[2], diff) < 0 then redis.call('SET', KEYS[2], 0, 'KEEPTTL') end
end
return math.floor(tokens)
