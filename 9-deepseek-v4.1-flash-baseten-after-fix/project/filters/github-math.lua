-- Keep $...$ and $$...$$ as math in the GitHub-flavoured Markdown build, where
-- pandoc would otherwise pass the delimiters through as literal text.

local function replace_delims(el)
  if el.text then
    el.text = el.text:gsub("%$%$(.-)%$%$", "\\[%1\\]")
    el.text = el.text:gsub("%$(.-)%$", "\\\\(%1\\\\)")
  end
  return el
end

return {
  { Str = replace_delims },
}
