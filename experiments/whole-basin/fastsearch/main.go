// Fast, exact bidirectional path search. Snap and output geometry stay in the atlas.
package main

import (
	"bufio"
	"container/heap"
	"encoding/binary"
	"encoding/json"
	"errors"
	"io"
	"log"
	"math"
	"os"
	"sort"
	"time"
)

type Graph struct {
	ids         []int64
	offsets, to []uint32
	edge        []int32
	weight      []float64
}

func load(path string) (*Graph, error) {
	f, e := os.Open(path)
	if e != nil {
		return nil, e
	}
	defer f.Close()
	r := bufio.NewReaderSize(f, 1<<20)
	header := make([]byte, 16)
	if _, e = io.ReadFull(r, header); e != nil {
		return nil, e
	}
	if string(header[:8]) != "WATERG01" {
		return nil, errors.New("invalid graph identifier")
	}
	n, m := binary.LittleEndian.Uint32(header[8:]), binary.LittleEndian.Uint32(header[12:])
	if n == 0 || n > 10000000 || m > 50000000 {
		return nil, errors.New("invalid graph size")
	}
	g := &Graph{make([]int64, n), make([]uint32, n+1), make([]uint32, m), make([]int32, m), make([]float64, m)}
	for _, a := range []any{g.ids, g.offsets, g.to, g.edge, g.weight} {
		if e = binary.Read(r, binary.LittleEndian, a); e != nil {
			return nil, e
		}
	}
	if g.offsets[n] != m {
		return nil, errors.New("invalid offsets")
	}
	for i, d := range g.to {
		if d >= n || g.edge[i] == 0 || g.weight[i] < 0 || math.IsNaN(g.weight[i]) || math.IsInf(g.weight[i], 0) {
			return nil, errors.New("invalid graph arc")
		}
	}
	for i := 1; i < len(g.ids); i++ {
		if g.ids[i] <= g.ids[i-1] || g.offsets[i] < g.offsets[i-1] || g.offsets[i] > m {
			return nil, errors.New("invalid graph topology")
		}
	}
	return g, nil
}

type Anchor struct {
	ID   int64
	Cost float64
}
type Query struct {
	A, B    []Anchor
	Timeout float64
	Bound   *float64
}
type Response struct {
	E     string  `json:"error,omitempty"`
	A     int     `json:"a"`
	B     int     `json:"b"`
	Edges []int32 `json:"edges,omitempty"`
}
type Node struct {
	i uint32
	d float64
}
type Queue []Node

func (q Queue) Len() int           { return len(q) }
func (q Queue) Less(i, j int) bool { return q[i].d < q[j].d || (q[i].d == q[j].d && q[i].i < q[j].i) }
func (q Queue) Swap(i, j int)      { q[i], q[j] = q[j], q[i] }
func (q *Queue) Push(v any)        { *q = append(*q, v.(Node)) }
func (q *Queue) Pop() any          { a := *q; v := a[len(a)-1]; *q = a[:len(a)-1]; return v }

type Seen struct {
	d             float64
	epoch, parent uint32
	edge          int32
	root          int32
}
type Search struct {
	g     *Graph
	marks [2][]Seen
	q     [2]Queue
	epoch uint32
}

func (s *Search) solve(v Query) Response {
	if len(v.A) == 0 || len(v.B) == 0 || len(v.A) > 256 || len(v.B) > 256 {
		return Response{E: "invalid_anchors"}
	}
	if math.IsNaN(v.Timeout) || v.Timeout <= 0 {
		return Response{E: "query_budget_exceeded"}
	}
	g := s.g
	s.epoch++
	if s.epoch == 0 {
		clear(s.marks[0])
		clear(s.marks[1])
		s.epoch++
	}
	k := s.epoch
	until := time.Now().Add(time.Duration(math.Min(v.Timeout, 120) * float64(time.Second)))
	limit := math.Inf(1)
	if v.Bound != nil {
		limit = *v.Bound
	}
	found := false
	var join uint32
	for w, ends := range [][]Anchor{v.A, v.B} {
		s.q[w] = s.q[w][:0]
		for j, a := range ends {
			if a.Cost < 0 || math.IsNaN(a.Cost) || math.IsInf(a.Cost, 0) {
				return Response{E: "invalid_anchors"}
			}
			i := sort.Search(len(g.ids), func(i int) bool { return g.ids[i] >= a.ID })
			if i == len(g.ids) || g.ids[i] != a.ID {
				continue
			}
			m := &s.marks[w][i]
			if m.epoch == k && m.d <= a.Cost {
				continue
			}
			*m = Seen{d: a.Cost, epoch: k, root: int32(j)}
			heap.Push(&s.q[w], Node{uint32(i), a.Cost})
			other := s.marks[1-w][i]
			if other.epoch == k && other.d+a.Cost < limit {
				limit = other.d + a.Cost
				join = uint32(i)
				found = true
			}
		}
	}
	visited := 0
	for len(s.q[0]) > 0 && len(s.q[1]) > 0 {
		if s.q[0][0].d+s.q[1][0].d >= limit {
			break
		}
		visited++
		if visited%512 == 0 && time.Now().After(until) {
			return Response{E: "query_budget_exceeded"}
		}
		w := 0
		if s.q[1][0].d < s.q[0][0].d {
			w = 1
		}
		n := heap.Pop(&s.q[w]).(Node)
		if n.d != s.marks[w][n.i].d {
			continue
		}
		for i := g.offsets[n.i]; i < g.offsets[n.i+1]; i++ {
			dest := g.to[i]
			d := n.d + g.weight[i]
			m := &s.marks[w][dest]
			if d >= limit || (m.epoch == k && d >= m.d) {
				continue
			}
			edge := g.edge[i]
			if w == 1 {
				edge = -edge
			}
			*m = Seen{d: d, epoch: k, parent: n.i, edge: edge}
			heap.Push(&s.q[w], Node{dest, d})
			other := s.marks[1-w][dest]
			if other.epoch == k && d+other.d < limit {
				limit = d + other.d
				join = dest
				found = true
			}
		}
	}
	if !found {
		return Response{E: "no_better_path"}
	}
	out := Response{}
	cur := join
	for s.marks[0][cur].edge != 0 {
		m := s.marks[0][cur]
		out.Edges = append(out.Edges, m.edge)
		cur = m.parent
	}
	out.A = int(s.marks[0][cur].root)
	for i, j := 0, len(out.Edges)-1; i < j; i, j = i+1, j-1 {
		out.Edges[i], out.Edges[j] = out.Edges[j], out.Edges[i]
	}
	cur = join
	for s.marks[1][cur].edge != 0 {
		m := s.marks[1][cur]
		out.Edges = append(out.Edges, m.edge)
		cur = m.parent
	}
	out.B = int(s.marks[1][cur].root)
	return out
}
func main() {
	if len(os.Args) != 2 {
		log.Fatal("usage: fastsearch compact.graph")
	}
	g, e := load(os.Args[1])
	if e != nil {
		log.Fatal(e)
	}
	s := Search{g: g, marks: [2][]Seen{make([]Seen, len(g.ids)), make([]Seen, len(g.ids))}}
	in := bufio.NewScanner(os.Stdin)
	in.Buffer(make([]byte, 4096), 1<<20)
	out := bufio.NewWriter(os.Stdout)
	enc := json.NewEncoder(out)
	if e = enc.Encode(map[string]bool{"ready": true}); e != nil {
		log.Fatal(e)
	}
	out.Flush()
	for in.Scan() {
		var q Query
		v := Response{E: "invalid_request"}
		if json.Unmarshal(in.Bytes(), &q) == nil {
			v = s.solve(q)
		}
		if e = enc.Encode(v); e != nil {
			log.Fatal(e)
		}
		if e = out.Flush(); e != nil {
			log.Fatal(e)
		}
	}
	if e = in.Err(); e != nil {
		log.Fatal(e)
	}
}
