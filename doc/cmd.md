# mininet
```
mininet> dump


sudo mnexec -a XX bash
```

# 21.1

# 12.2

```
curl -X POST http://localhost:8080/qos/rules \
    -H "Content-Type: application/json" \
    -d '{
    "name": "test_bw_guarantee",
    "src_ip": "10.1.1.1",
    "dst_ip": "10.1.3.1",
    "guarantee": "bandwidth",
    "target_bps": 10,
    "dscp": 46,
    "priority": 100
    }'

hm31:
iperf -s -u -i 1

hm11
iperf -c 10.1.3.1 -u -b 20M -t 20 -i 1

hp1:
iperf -c 10.1.3.1 -u -b 100M -t 10 -i 1

```

# 14


```
curl -X POST http://localhost:8080/qos/rules \
-H "Content-Type: application/json" \
-d '{
    "name": "load_balance_test",
    "src_ip": "10.1.1.1",
    "dst_ip": "10.1.3.1",
    "guarantee": "load_balance",
    "priority": 100
}'


ts2
ts2 iperf -s -u &

ts1
ts1 iperf -c 10.0.1.102 -t 60 -b 400M
```