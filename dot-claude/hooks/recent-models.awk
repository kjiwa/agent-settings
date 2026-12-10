# Prints each model that sent a reply at or after the ISO 8601 UTC time `since`.
# Quotes inside message text are JSON-escaped, so only a reply's own fields match.
index($0, "\"message\":{\"model\":\"claude-") && match($0, /"message":[{]"model":"claude-[^"]*/) {
  model = substr($0, RSTART, RLENGTH)
  sub(/.*"/, "", model)
  if (!(model in seen) && reply_time($0) >= since) {
    seen[model] = 1
    print model
  }
}

# The last "timestamp" on a line is the transcript row's own.
function reply_time(line,    stamp) {
  while (match(line, /"timestamp":"[^"]*/)) {
    stamp = substr(line, RSTART + 13, RLENGTH - 13)
    line = substr(line, RSTART + RLENGTH)
  }
  return stamp
}
