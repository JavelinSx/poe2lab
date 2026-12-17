-- PoE2Lab GUI companion. Operate the native PoB import controls and export a build.
-- No OAuth data is exchanged with the caller.
do
  local original = launch.OnFrame
  local state, nextCheck, started = "start", 0, os.time()
  local function publish(name, value)
    local f = assert(io.open(name..".tmp", "wb"))
    assert(f:write(value))
    assert(f:close())
    assert(os.rename(name..".tmp", name))
  end
  local function fail()
    state = "end"
    publish("failed.flag", "1")
  end
  local function tick()
    if os.time() - started > 600 then return fail() end
    if not main or main.mode ~= "BUILD" then return end
    local build = main.modes.BUILD
    local tab = build.importTab
    if not tab then return end
    if state == "start" then
      build.viewMode = "IMPORT"
      tab.controls.accountRealm:SelByValue("PoE2", "id")
      publish("ready.flag", "1")
      state = "login"
      tab.controls.authenticateButton.onClick()
    elseif state == "login" then
      if tab.charImportMode == "SELECTCHAR" and tab.lastCharList then
        tab:BuildCharacterList(nil)
        local characters = {}
        for i, row in ipairs(tab.controls.charSelect.list) do
          local c = row.char
          characters[i] = {name=c.name, class=c.class, level=c.level, league=c.league}
        end
        if #characters == 0 then return fail() end
        publish("characters.json", require("dkjson").encode(characters))
        state = "choose"
      elseif tab.charImportMode == "GETACCOUNTNAME" or tab.charImportMode == "GETSESSIONID"
        or (tab.charImportMode == "AUTHENTICATION" and type(tab.charImportStatus) == "string") then
        fail()
      end
    elseif state == "choose" then
      local f = io.open("choice.txt", "r")
      if not f then return end
      local index = tonumber(f:read("*a"))
      f:close()
      tab:BuildCharacterList(nil)
      assert(tab.controls.charSelect.list[index])
      tab.controls.charSelect.selIndex = index
      state = "download"
      tab:DownloadCharacter(function(char)
        local ok = pcall(function()
          tab:ImportPassiveTreeAndJewels(char)
          tab:ImportItemsAndSkills(char)
          state = "export"
        end)
        if not ok then fail() end
      end)
    elseif state == "download" and tab.charImportMode ~= "IMPORTING" then
      fail()
    elseif state == "export" then
      publish("result.xml", assert(build:SaveDB("code")))
      state = "end"
    end
  end
  function launch:OnFrame(...)
    original(self, ...)
    if state ~= "end" and GetTime() >= nextCheck then
      nextCheck = GetTime() + 250
      if not pcall(tick) then fail() end
    end
  end
end
