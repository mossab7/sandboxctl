# Read only the explicitly supplied AppSBX JSON Lines stream with jq -n.
def fixture_processes($filter):
  if ($filter | type) != "object" or
     (($filter | keys) - ["id", "name", "owner", "parent"] | length) != 0 or
     any($filter[]; type != "string")
  then error("expected synthetic process filters")
  else inputs
    | if .synthetic != true then error("expected labeled fixture data") else . end
    | select(.kind == "process")
    | . as $row
    | select(all($filter | to_entries[]; $row[.key] == .value))
  end;

def fixture_count($filter):
  (reduce fixture_processes($filter) as $row (0; . + 1))
  | {synthetic:true, kind:"count", count:.};
