#!/bin/sh
# CYBERDECK agent (Linux/macOS): только sh/awk/curl, ничего ставить не нужно
export LC_ALL=C
D="$HOME/.cyberdeck"
URL=$(sed -n 1p "$D/config"); TOKEN=$(sed -n 2p "$D/config")
OS=$(uname)
clean() { tr -d '"\\\n'; }
ncpu=$(getconf _NPROCESSORS_ONLN 2>/dev/null || sysctl -n hw.ncpu 2>/dev/null || echo 1)
host=$(hostname | clean)
if [ "$OS" = Linux ]; then
  model=$(awk -F: '/model name/{print $2;exit}' /proc/cpuinfo | sed 's/^ *//' | clean)
  osn=$( (. /etc/os-release 2>/dev/null; echo "$PRETTY_NAME") | clean)
  ramt=$(awk '/MemTotal/{print $2*1024}' /proc/meminfo)
  ipa=$(hostname -I 2>/dev/null | awk '{print $1}')
else
  model=$(sysctl -n machdep.cpu.brand_string 2>/dev/null | clean)
  osn="macOS $(sw_vers -productVersion 2>/dev/null)"
  ramt=$(sysctl -n hw.memsize 2>/dev/null)
  ipa=$(ipconfig getifaddr en0 2>/dev/null)
fi
info="{\"hostname\":\"$host\",\"os\":\"$osn\",\"python\":\"agent-sh\",\"cpu_model\":\"$model\",\"cores_physical\":null,\"cores_logical\":$ncpu,\"ram_total\":${ramt:-0},\"ip\":\"$ipa\"}"
snap() { grep '^cpu[0-9]' /proc/stat; }
netsum() { sed 's/:/ /' /proc/net/dev | awk 'NR>2 && $1!="lo"{r+=$2;t+=$10}END{printf "%d %d",r,t}'; }
n=0; procs="[]"; prev_rx=0; prev_tx=0
if [ "$OS" = Linux ]; then set -- $(netsum); prev_rx=$1; prev_tx=$2; fi
while :; do
  if [ "$OS" = Linux ]; then
    a=$(snap); sleep 1; b=$(snap)
    cores=$(printf '%s\n---\n%s\n' "$a" "$b" | awk '/^---/{s=1;next}{t=0;for(i=2;i<=NF;i++)t+=$i;idle=$5+$6;if(!s){T[$1]=t;I[$1]=idle;o[++n]=$1}else{dt=t-T[$1];di=idle-I[$1];v[$1]=dt>0?(dt-di)*100/dt:0}}END{for(i=1;i<=n;i++)printf "%s%.1f",(i>1?",":""),v[o[i]]}')
    total=$(echo "$cores" | awk -F, '{s=0;for(i=1;i<=NF;i++)s+=$i;printf "%.1f",s/NF}')
    set -- $(awk '/MemTotal/{t=$2}/MemAvailable/{a=$2}/SwapTotal/{st=$2}/SwapFree/{sf=$2}END{printf "%d %d %d %d",t*1024,(t-a)*1024,st*1024,(st-sf)*1024}' /proc/meminfo)
    mt=$1; mu=$2; st=$3; su=$4
    set -- $(netsum); down=$(($1-prev_rx)); up=$(($2-prev_tx)); prev_rx=$1; prev_tx=$2
    [ "$down" -lt 0 ] && down=0; [ "$up" -lt 0 ] && up=0
    if [ $((n%3)) -eq 0 ]; then
      procs="[$(top -bn2 -d0.3 | awk -v n="$ncpu" '/^ *PID /{f++;k=0;next} f==2&&k<8&&NF>=12{gsub(/[^A-Za-z0-9._+-]/,"",$12);printf "%s{\"pid\":%d,\"name\":\"%s\",\"cpu\":%.1f,\"mem\":%.1f}",(k?",":""),$1,substr($12,1,22),$9/n,$10;k++}')]"
    fi
    upt=$(cut -d. -f1 /proc/uptime)
    load=$(awk '{printf "[%s,%s,%s]",$1,$2,$3}' /proc/loadavg)
    freq=$(awk '/cpu MHz/{s+=$4;c++}END{if(c)printf "%d",s/c;else printf "null"}' /proc/cpuinfo)
    t=$(cat /sys/class/thermal/thermal_zone0/temp 2>/dev/null)
    if [ -n "$t" ]; then temp=$(awk -v t="$t" 'BEGIN{printf "%.1f",t/1000}'); else temp=null; fi
    cap=$(cat /sys/class/power_supply/BAT0/capacity 2>/dev/null)
    if [ -n "$cap" ]; then bs=$(cat /sys/class/power_supply/BAT0/status); if [ "$bs" = Discharging ]; then pl=false; else pl=true; fi; battery="{\"percent\":$cap,\"plugged\":$pl}"; else battery=null; fi
    nproc=$(ls -d /proc/[0-9]* 2>/dev/null | wc -l)
    ts=$(date +%s.%N)
  else
    sleep 1
    total=$(top -l 2 -n 0 -s 1 | awk '/CPU usage/{l=$0}END{n=split(l,a," ");for(i=1;i<=n;i++)if(a[i]=="idle"){x=a[i-1];gsub("%","",x);printf "%.1f",100-x}}'); [ -z "$total" ] && total=0
    cores="$total"
    pgs=$(vm_stat | awk '/page size/{gsub("[^0-9]","",$8);print $8}')
    fr=$(vm_stat | awk -v ps="${pgs:-4096}" '/Pages free/{f+=$3}/Pages inactive/{f+=$3}/Pages speculative/{f+=$3}END{printf "%d",f*ps}')
    mt=${ramt:-0}; mu=$((mt-fr)); st=0; su=0
    set -- $(netstat -ib | awk '/^en0/ && $3 ~ /Link/{print $7,$10;exit}'); down=0; up=0
    if [ $((n%3)) -eq 0 ]; then
      procs="[$(ps -Aro pid,pcpu,pmem,comm | awk -v n="$ncpu" 'NR>1&&NR<=9{c=$4;m=split(c,p,"/");gsub(/[^A-Za-z0-9._+-]/,"",p[m]);printf "%s{\"pid\":%d,\"name\":\"%s\",\"cpu\":%.1f,\"mem\":%.1f}",(NR>2?",":""),$1,substr(p[m],1,22),$2/n,$3}')]"
    fi
    upt=$(( $(date +%s) - $(sysctl -n kern.boottime | sed 's/.*sec = \([0-9]*\).*/\1/') )); load=null; freq=null; temp=null; battery=null; nproc=null; ts=$(date +%s)
  fi
  set -- $(df -Pk / | awk 'NR==2{printf "%d %d",$3*1024,$2*1024}'); du=$1; dt=$2
  mp=$(awk -v u="$mu" -v t="$mt" 'BEGIN{printf "%.1f",(t>0?u*100/t:0)}')
  sp=$(awk -v u="$su" -v t="$st" 'BEGIN{printf "%.1f",(t>0?u*100/t:0)}')
  dp=$(awk -v u="$du" -v t="$dt" 'BEGIN{printf "%.1f",(t>0?u*100/t:0)}')
  body="{\"stats\":{\"ts\":$ts,\"cpu\":[$cores],\"cpu_total\":$total,\"freq\":$freq,\"mem\":{\"percent\":$mp,\"used\":$mu,\"total\":$mt},\"swap\":{\"percent\":$sp,\"used\":$su,\"total\":$st},\"disk\":{\"percent\":$dp,\"used\":$du,\"total\":$dt},\"net\":{\"up\":$up,\"down\":$down},\"load\":$load,\"temp\":$temp,\"battery\":$battery,\"procs\":$procs,\"uptime\":$upt,\"nproc\":$nproc},\"info\":$info}"
  if [ -n "$CD_DRYRUN" ]; then echo "$body"; exit 0; fi
  curl -fsS -m 10 -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' --data-binary "$body" "$URL/api/agent/push" >/dev/null 2>&1 || sleep 5
  n=$((n+1))
done
