-- bezel.lua: bezel compensation for a video spanning the three portrait monitors.
--
-- Without it the picture runs on from one panel's last pixel to the next panel's first, so
-- anything crossing a bezel jumps sideways. With it the video is laid out as if the bezels
-- were screen too, and the strip that falls behind each bezel is not shown.
--
-- How: a generated MAIN-hook shader drops the source columns behind each bezel (a plain copy of
-- whole texels, no resampling), and video-scale-x/y + video-pan-x give the narrower image its
-- real size and place. Not video-aspect-override: mpv applies that in the decoder, which would
-- restart the filter chain (mpv-sr's upscaler) on every change.
--
-- Active while the window spans the three panels (its aspect = three panels side by side) and
-- `enabled` is on. Keys: Ctrl+b on/off, Ctrl+[ / Ctrl+] both gaps -/+, Ctrl+{ / Ctrl+} the right
-- gap only, w / W (e) fill less / more (replaces panscan while active). Gaps are saved to
-- ~~/script-opts/bezel.conf.

local mp = require "mp"
local options = require "mp.options"
local utils = require "mp.utils"

local o = {
    enabled = true,
    -- One panel as mounted (Dell U2725QE, portrait), physical pixels.
    panel_w = 2160,
    panel_h = 3840,
    -- Panel pixels hidden behind the left and right seam. Default from Dell's frame size:
    -- (353.51 - 335.664 mm active) / 0.1554 mm per pixel = 115; the air gap between the
    -- monitors is not in it. Replace by calibrating (bezel-calibrate), which saves the result.
    gap1 = 115,
    gap2 = 115,
    step = 2,  -- calibration step in panel pixels (a UI increment)
}
options.read_options(o, "bezel")

local DRIVEN = {"panscan", "video-zoom", "video-scale-x", "video-scale-y", "video-pan-x"}
local cache = mp.command_native({"expand-path", "~~cache/bezel"})
local saved, fill, shader, last_key = nil, 0, nil, nil

local function spanning(w, h)
    return h > 0 and math.abs(w / h / (3 * o.panel_w / o.panel_h) - 1) < 0.01
end

-- All in window pixels. The video is fitted to a virtual canvas = the three panels plus both
-- gaps; returns the source fractions that land in a gap, the video's size, and the window x of
-- its left edge once the gap columns are gone.
local function geometry(w, h, dw, dh, f)
    local p = w / 3
    local r = p / o.panel_w
    local g1 = {p, p + o.gap1 * r}
    local gaps = {g1, {g1[2] + p, g1[2] + p + o.gap2 * r}}
    local v = w + (o.gap1 + o.gap2) * r
    local fit, full = math.min(v / dw, h / dh), math.max(v / dw, h / dh)
    local s = fit + f * (full - fit)
    local vw, vh = dw * s, dh * s
    local x0 = (v - vw) / 2
    local cuts, shift = {}, 0
    for _, g in ipairs(gaps) do
        local a, b = math.max(g[1], x0), math.min(g[2], x0 + vw)
        if b > a then cuts[#cuts + 1] = {(a - x0) / vw, (b - x0) / vw} end
        shift = shift + math.min(math.max(x0 - g[1], 0), g[2] - g[1])
    end
    return cuts, vw, vh, x0 - shift
end

local function mkdir(path)
    local r = mp.command_native({name = "subprocess", args = {"mkdir", "-p", path}, playback_only = false})
    if r.status ~= 0 then error("bezel: cannot create " .. path) end
end

-- cuts = {{first texel, count}, ...}; nil = no shader
local function set_shader(tw, cuts, removed)
    local path = nil
    if cuts and removed > 0 then
        local name = ("bezel-%d"):format(tw)
        for _, c in ipairs(cuts) do name = name .. ("-%d+%d"):format(c[1], c[2]) end
        path = cache .. "/" .. name .. ".glsl"
        if not utils.file_info(path) then
            local lines = {
                "//!HOOK MAIN", "//!BIND HOOKED", "//!DESC bezel: drop the columns behind the bezels",
                ("//!WIDTH HOOKED.w %d -"):format(removed),
                ("//!WHEN HOOKED.w %d ="):format(tw),
                "vec4 hook() {",
                ("    float x = floor(HOOKED_pos.x * %d.0);"):format(tw - removed),
            }
            for _, c in ipairs(cuts) do lines[#lines + 1] = ("    if (x >= %d.0) x += %d.0;"):format(c[1], c[2]) end
            lines[#lines + 1] = "    return HOOKED_tex(vec2((x + 0.5) * HOOKED_pt.x, HOOKED_pos.y));"
            lines[#lines + 1] = "}"
            mkdir(cache)
            local f = assert(io.open(path, "w"))
            f:write(table.concat(lines, "\n") .. "\n")
            f:close()
        end
    end
    if path == shader then return end
    if shader then mp.commandv("change-list", "glsl-shaders", "remove", shader) end
    if path then mp.commandv("change-list", "glsl-shaders", "append", path) end
    shader = path
end

local apply

local function add_fill(d)
    fill = math.min(1, math.max(0, fill + d))
    mp.osd_message(("bezel fill %.1f"):format(fill))
    apply()
end

local function release()
    if not saved then return end
    set_shader(nil)
    saved.panscan = fill
    for p, v in pairs(saved) do mp.set_property_native(p, v) end
    for _, k in ipairs({"w", "W", "e"}) do mp.remove_key_binding("bezel-fill-" .. k) end
    saved, last_key = nil, nil
end

apply = function()
    local d = mp.get_property_native("osd-dimensions")
    local vp = mp.get_property_native("video-out-params")
    if not (o.enabled and d and vp and vp.w and vp.dw and spanning(d.w, d.h)) then return release() end
    if not saved then
        saved = {}
        for _, p in ipairs(DRIVEN) do saved[p] = mp.get_property_native(p) end
        fill = saved.panscan
        mp.add_forced_key_binding("w", "bezel-fill-w", function() add_fill(-0.1) end, {repeatable = true})
        mp.add_forced_key_binding("W", "bezel-fill-W", function() add_fill(0.1) end, {repeatable = true})
        mp.add_forced_key_binding("e", "bezel-fill-e", function() add_fill(0.1) end, {repeatable = true})
    end
    local key = table.concat({d.w, d.h, vp.w, vp.dw, vp.dh, fill, o.gap1, o.gap2}, " ")
    if key == last_key then return end
    last_key = key

    local cuts, vw, vh, left = geometry(d.w, d.h, vp.dw, vp.dh, fill)
    local texels, removed = {}, 0
    for _, c in ipairs(cuts) do
        local a = math.floor(c[1] * vp.w + 0.5)
        local n = math.floor(c[2] * vp.w + 0.5) - a
        if n > 0 then texels[#texels + 1] = {a, n}; removed = removed + n end
    end
    set_shader(vp.w, texels, removed)
    local width = vw * (vp.w - removed) / vp.w  -- shown width once the gap columns are gone
    local m = math.min(d.w / vp.dw, d.h / vp.dh)  -- mpv's own fit of the video into the window
    mp.set_property_number("panscan", 0)
    mp.set_property_number("video-zoom", 0)
    mp.set_property_number("video-scale-x", width / (vp.dw * m))
    mp.set_property_number("video-scale-y", vh / (vp.dh * m))
    mp.set_property_number("video-pan-x", (left - (d.w - width) / 2) / width)
end

local function save()
    local dir = mp.command_native({"expand-path", "~~/script-opts"})
    mkdir(dir)
    local f = assert(io.open(dir .. "/bezel.conf", "w"))
    f:write("# written by bezel.lua (Ctrl+[ ] / Ctrl+{ }); gaps in panel pixels\n")
    for _, k in ipairs({"enabled", "panel_w", "panel_h", "gap1", "gap2", "step"}) do
        f:write(("%s=%s\n"):format(k, o[k] == true and "yes" or o[k] == false and "no" or tostring(o[k])))
    end
    f:close()
end

local function add_gap(d1, d2)
    o.gap1, o.gap2 = math.max(0, o.gap1 + d1), math.max(0, o.gap2 + d2)
    save()
    mp.osd_message(("bezel gaps %d / %d px%s"):format(o.gap1, o.gap2, saved and "" or " (not spanning)"))
    apply()
end

mp.add_key_binding("Ctrl+b", "bezel-toggle", function()
    o.enabled = not o.enabled
    mp.osd_message("bezel compensation " .. (o.enabled and "on" or "off"))
    apply()
end)
mp.add_key_binding("Ctrl+[", "bezel-less", function() add_gap(-o.step, -o.step) end, {repeatable = true})
mp.add_key_binding("Ctrl+]", "bezel-more", function() add_gap(o.step, o.step) end, {repeatable = true})
mp.add_key_binding("Ctrl+{", "bezel-right-less", function() add_gap(0, -o.step) end, {repeatable = true})
mp.add_key_binding("Ctrl+}", "bezel-right-more", function() add_gap(0, o.step) end, {repeatable = true})
mp.observe_property("osd-dimensions", "native", apply)
mp.observe_property("video-out-params", "native", apply)
