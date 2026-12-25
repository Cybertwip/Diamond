module diamond/ram64

go 1.24.0

require (
	diamond/hyper64 v0.0.0
	github.com/gorilla/websocket v1.5.3
	github.com/grandcat/zeroconf v1.0.0
	golang.org/x/sys v0.41.0
)

require (
	github.com/cenkalti/backoff v2.2.1+incompatible // indirect
	github.com/miekg/dns v1.1.56 // indirect
	golang.org/x/mod v0.23.0 // indirect
	golang.org/x/net v0.50.0 // indirect
	golang.org/x/sync v0.11.0 // indirect
	golang.org/x/tools v0.30.0 // indirect
)

replace diamond/hyper64 => ../HyperLauncher/native
