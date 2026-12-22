#!/bin/bash
# same.sh OLD NEW WORK [COUNT]: whether two copies of CloseDesk (folders with src/) read the same made-up mail alike.
# Four mailboxes of COUNT emails (200) each; every table and about 190 pages are compared byte for byte, but for ids and
# clock times. PY: the Python to use.
OLD=$(readlink -f $1); NEW=$(readlink -f $2); mkdir -p $3; WORK=$(readlink -f $3); COUNT=${4:-200}
HERE=$(dirname $(readlink -f $0)); PY=${PY:-python}
one() {  # which, its code, the mailbox
  $PY $HERE/read.py $2 $WORK/mail-$COUNT-$3 $WORK/$1-$3 && rm -rf $WORK/pages-$1-$3 && $PY $HERE/dump.py $2 $WORK/$1-$3 $WORK/pages-$1-$3
}
for n in 1 2 3 4; do [ -d $WORK/mail-$COUNT-$n ] || $PY $HERE/mailbox.py $WORK/mail-$COUNT-$n $COUNT 1$n & done; wait
for which in old new; do
  [ $which = old ] && code=$OLD || code=$NEW
  for n in 1 2 3 4; do one $which $code $n > $WORK/$which-$n.log 2>&1 & done; wait
done
for n in 1 2 3 4; do
  grep -h "read (\|same ids\|Error" $WORK/old-$n.log $WORK/new-$n.log
  diff -rq $WORK/pages-old-$n $WORK/pages-new-$n > $WORK/$n.diff && echo "SAME $n" || { echo "DIFFERS $n"; head -5 $WORK/$n.diff; }
done
