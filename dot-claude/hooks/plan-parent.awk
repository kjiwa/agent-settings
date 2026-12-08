NR==1 { for (i = 1; i <= NF; i++) { if ($i == "id") idcol = i; if ($i == "parent") col = i }; next }
idcol && col && $idcol == ENVIRON["PLAN_ID"] { print $col }
