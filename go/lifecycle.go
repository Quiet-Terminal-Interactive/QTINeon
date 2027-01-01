package qtineon

import (
	"fmt"
	"sync"
)

// State is the lifecycle state of a NeonRelay, NeonHost or NeonClient.
type State uint8

const (
	StateCreated State = iota
	StateStarting
	StateRunning
	StateStopping
	StateStopped
	StateFailed
)

func (s State) String() string {
	switch s {
	case StateCreated:
		return "CREATED"
	case StateStarting:
		return "STARTING"
	case StateRunning:
		return "RUNNING"
	case StateStopping:
		return "STOPPING"
	case StateStopped:
		return "STOPPED"
	case StateFailed:
		return "FAILED"
	}
	return fmt.Sprintf("State(%d)", uint8(s))
}

// lifecycle implements CREATED -> STARTING -> RUNNING | FAILED and RUNNING -> STOPPING -> STOPPED | FAILED.
type lifecycle struct {
	mu    sync.Mutex
	state State
}

func (l *lifecycle) start(doStart func() error) error {
	l.mu.Lock()
	if l.state != StateCreated {
		s := l.state
		l.mu.Unlock()
		return fmt.Errorf("cannot start from state: %v", s)
	}
	l.state = StateStarting
	l.mu.Unlock()
	if err := doStart(); err != nil {
		l.set(StateFailed)
		return err
	}
	l.set(StateRunning)
	return nil
}

func (l *lifecycle) stop(doStop func() error) error {
	l.mu.Lock()
	if l.state != StateRunning {
		s := l.state
		l.mu.Unlock()
		return fmt.Errorf("cannot stop from state: %v", s)
	}
	l.state = StateStopping
	l.mu.Unlock()
	if err := doStop(); err != nil {
		l.set(StateFailed)
		return err
	}
	l.set(StateStopped)
	return nil
}

func (l *lifecycle) set(s State) {
	l.mu.Lock()
	l.state = s
	l.mu.Unlock()
}

func (l *lifecycle) get() State {
	l.mu.Lock()
	defer l.mu.Unlock()
	return l.state
}

func (l *lifecycle) running() bool {
	return l.get() == StateRunning
}

// safely runs step, logging a panic (for example from an application callback) instead of letting it end the loop.
func safely(logf func(msg string, args ...any), step func()) {
	defer func() {
		if r := recover(); r != nil {
			logf("Unexpected error in loop; continuing", "error", r)
		}
	}()
	step()
}
