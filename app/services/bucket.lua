-- Token bucket helpers shared by the limiter scripts. Rates are per millisecond.
local function level(key, capacity, rate, now)
  local v = redis.call('HMGET', key, 'tokens', 'ts')
  local tokens = tonumber(v[1])
  if tokens == nil then return capacity end
  local elapsed = math.max(0, now - tonumber(v[2]))
  return math.min(capacity, tokens + elapsed * rate)
end

-- Kept for 60 s plus the time the bucket needs to refill, so a negative balance is not forgotten.
local function save(key, tokens, capacity, rate, now)
  redis.call('HSET', key, 'tokens', tokens, 'ts', now)
  redis.call('PEXPIRE', key, 60000 + math.ceil((capacity - tokens) / rate))
end

local function wait(missing, rate)
  return math.max(1, math.ceil(missing / rate / 1000))
end

local t = redis.call('TIME')
local sec = tonumber(t[1])
local now = sec * 1000 + math.floor(tonumber(t[2]) / 1000)
