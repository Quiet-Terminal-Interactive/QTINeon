module github.com/Quiet-Terminal-Interactive/QTINeon/conformance/runners/go

go 1.22

require github.com/Quiet-Terminal-Interactive/QTINeon/go/v2 v2.0.0

require (
	github.com/pion/dtls/v2 v2.2.12 // indirect
	github.com/pion/logging v0.2.2 // indirect
	github.com/pion/transport/v2 v2.2.4 // indirect
	golang.org/x/crypto v0.18.0 // indirect
	golang.org/x/net v0.20.0 // indirect
	golang.org/x/sys v0.16.0 // indirect
)

replace github.com/Quiet-Terminal-Interactive/QTINeon/go/v2 => ../../../go
