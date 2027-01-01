package qtineon

import (
	"sort"
	"sync"
	"time"
)

type ackEntry struct {
	packet        NeonPacket
	destinationID uint8
	sentAt        time.Time
	retries       int
	order         uint64
}

// ackTracker tracks packets waiting for an ACK and decides when to resend them. A tracked packet is resent each time the timeout passes without an ACK; after maxRetries resends, the next timeout reports it as failed. Safe for concurrent use.
type ackTracker struct {
	mu         sync.Mutex
	timeout    time.Duration
	maxRetries int
	pending    map[uint16]*ackEntry
	counter    uint64
}

func newAckTracker(timeoutMs, maxRetries int) *ackTracker {
	return &ackTracker{
		timeout:    time.Duration(timeoutMs) * time.Millisecond,
		maxRetries: maxRetries,
		pending:    make(map[uint16]*ackEntry),
	}
}

func (a *ackTracker) track(packet NeonPacket, now time.Time) {
	a.mu.Lock()
	defer a.mu.Unlock()
	a.counter++
	a.pending[packet.Header.Sequence] = &ackEntry{packet: packet, destinationID: packet.Header.DestinationID, sentAt: now, order: a.counter}
}

func (a *ackTracker) acknowledge(sequence uint16) bool {
	a.mu.Lock()
	defer a.mu.Unlock()
	_, ok := a.pending[sequence]
	delete(a.pending, sequence)
	return ok
}

func (a *ackTracker) forgetDestination(destinationID uint8) {
	a.mu.Lock()
	defer a.mu.Unlock()
	for seq, e := range a.pending {
		if e.destinationID == destinationID {
			delete(a.pending, seq)
		}
	}
}

// process returns the packets due for a resend (marking them resent) and the sequences that failed, in tracking order.
func (a *ackTracker) process(now time.Time) (resend []NeonPacket, failed []uint16) {
	a.mu.Lock()
	defer a.mu.Unlock()
	seqs := make([]uint16, 0, len(a.pending))
	for seq := range a.pending {
		seqs = append(seqs, seq)
	}
	sort.Slice(seqs, func(i, j int) bool { return a.pending[seqs[i]].order < a.pending[seqs[j]].order })
	for _, seq := range seqs {
		e := a.pending[seq]
		if now.Sub(e.sentAt) < a.timeout {
			continue
		}
		if e.retries >= a.maxRetries {
			failed = append(failed, seq)
			delete(a.pending, seq)
		} else {
			e.retries++
			e.sentAt = now
			resend = append(resend, e.packet)
		}
	}
	return resend, failed
}

func (a *ackTracker) hasPending() bool {
	a.mu.Lock()
	defer a.mu.Unlock()
	return len(a.pending) > 0
}

// DuplicateWindow is how many sequence numbers are remembered per sender to detect duplicates.
const DuplicateWindow = 1024

type duplicateWindow struct {
	seen  map[uint16]struct{}
	order []uint16
}

// duplicateFilter remembers the last DuplicateWindow acknowledged sequences of each sender. Safe for concurrent use.
type duplicateFilter struct {
	mu      sync.Mutex
	windows map[uint8]*duplicateWindow
}

func newDuplicateFilter() *duplicateFilter {
	return &duplicateFilter{windows: make(map[uint8]*duplicateWindow)}
}

// firstTime records (senderID, sequence) and reports whether it was seen for the first time.
func (d *duplicateFilter) firstTime(senderID uint8, sequence uint16) bool {
	d.mu.Lock()
	defer d.mu.Unlock()
	w := d.windows[senderID]
	if w == nil {
		w = &duplicateWindow{seen: make(map[uint16]struct{})}
		d.windows[senderID] = w
	}
	if _, dup := w.seen[sequence]; dup {
		return false
	}
	w.seen[sequence] = struct{}{}
	w.order = append(w.order, sequence)
	if len(w.order) > DuplicateWindow {
		delete(w.seen, w.order[0])
		w.order = w.order[1:]
	}
	return true
}

func (d *duplicateFilter) forget(senderID uint8) {
	d.mu.Lock()
	defer d.mu.Unlock()
	delete(d.windows, senderID)
}
