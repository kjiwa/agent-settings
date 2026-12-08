NR==1 { for (i = 1; i <= NF; i++) { if ($i == "id") idcol = i; if ($i == "code") codecol = i; if ($i == "message") msgcol = i }; next }
idcol && codecol && msgcol && ($idcol == ENVIRON["PLAN_ID"] || (ENVIRON["PLAN_PARENT"] != "" && $idcol == ENVIRON["PLAN_PARENT"])) \
  && $codecol != "underived-project" && $codecol != "pin-diverged" && $codecol != "status-behind-progress" \
  { print $idcol ": " $codecol ": " $msgcol }
