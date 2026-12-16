-- Belfry (docs/imap.md §7): Dovecot's passdb and userdb ask the onboarding service on the
-- internal network, with the hook token. Answers are lines: "ok" | "fail" | "unknown", then
-- key=value (the image has no JSON library).
local BACKEND = "http://onboarding:8100"
local TOKEN = nil
local client = nil

local function http()
  if client == nil then
    client = dovecot.http.client({timeout = 15000, max_attempts = 2})
  end
  return client
end

local function token()
  if TOKEN == nil then
    local f = io.open("/run/secrets/hook_token", "r")
    TOKEN = f:read("*l")
    f:close()
  end
  return TOKEN
end

local function enc(s)
  return (string.gsub(s or "", "([^%w%-%._~])", function(c)
    return string.format("%%%02X", string.byte(c))
  end))
end

local function ask(path, fields)
  local body = {}
  for k, v in pairs(fields) do table.insert(body, k .. "=" .. enc(v)) end
  local req = http():request({url = BACKEND .. path, method = "POST"})
  req:add_header("Authorization", "Bearer " .. token())
  req:add_header("Content-Type", "application/x-www-form-urlencoded")
  req:set_payload(table.concat(body, "&"))
  local res = req:submit()
  if res:status() ~= 200 then return "tempfail", {} end
  local out, state = {}, nil
  for line in string.gmatch(res:payload() .. "\n", "([^\n]*)\n") do
    if state == nil then
      state = line
    elseif line ~= "" then
      local k, v = string.match(line, "^([%w_]+)=(.*)$")
      if k then out[k] = v end
    end
  end
  return state or "tempfail", out
end

function auth_password_verify(req, pass)
  local state, out = ask("/internal/imap/auth", {
    user = req.user, password = pass, service = req.service, ip = req.remote_ip or ""})
  if state == "ok" then return dovecot.auth.PASSDB_RESULT_OK, out end
  if state == "fail" then return dovecot.auth.PASSDB_RESULT_PASSWORD_MISMATCH, "" end
  if state == "unknown" then return dovecot.auth.PASSDB_RESULT_USER_UNKNOWN, "" end
  return dovecot.auth.PASSDB_RESULT_INTERNAL_FAILURE, ""
end

-- a lookup without a password (LMTP, doveadm) never logs anybody in
function auth_passdb_lookup(req)
  return dovecot.auth.PASSDB_RESULT_USER_UNKNOWN, ""
end

function auth_userdb_lookup(req)
  local state, out = ask("/internal/imap/userdb", {user = req.user, service = req.service})
  if state == "ok" then return dovecot.auth.USERDB_RESULT_OK, out end
  if state == "unknown" then return dovecot.auth.USERDB_RESULT_USER_UNKNOWN, "" end
  return dovecot.auth.USERDB_RESULT_INTERNAL_FAILURE, ""
end

function script_init() return 0 end
function script_deinit() end
