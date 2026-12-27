#pragma once

// A partial contraction of the directed road graph. A shortcut joins two
// retained vertices by the cheapest path whose internal vertices were all
// eliminated. Only partitioning ignores direction and parallel edges.
class Shortcuts {
  Graph &graph;
  U32 vertices_, offsets_, heads_;
  const Id *vertex, *ptr, *head;
  std::vector<Id> index, transpose;
  Side forward, reverse;

  static U32 array(const std::vector<Id> &values) {
    U32 result(values.size());
    std::copy(values.begin(), values.end(), result.mutable_data());
    return result;
  }

public:
  // Greedy minimum-degree elimination bounds the number of boundary
  // vertices around any removed connected region. The remaining graph
  // has an arc in each direction for every possible shortcut, including
  // those that later prove unreachable in one or both directions.
  static py::tuple partition(const Graph &g, Id degree,
                             const std::vector<Id> &pinned) {
    if (degree > 64)
      throw std::invalid_argument("Excessive contraction degree");
    std::vector<std::vector<Id>> adj(g.n), buckets(degree + 1);
    std::vector<bool> removed(g.n), keep(g.n);
    for (Id u : pinned) {
      g.check(u);
      keep[u] = true;
    }
    auto enqueue = [&](Id u) {
      auto size = adj[u].size();
      if (!keep[u] && size <= degree)
        buckets[size].push_back(u);
    };
    for (Id u = 0; u < g.n; ++u) {
      auto &row = adj[u];
      auto collect = [&](Id v, Id) {
        if (u != v)
          row.push_back(v);
      };
      g.neighbors(u, false, collect);
      g.neighbors(u, true, collect);
      std::sort(row.begin(), row.end());
      row.erase(std::unique(row.begin(), row.end()), row.end());
      enqueue(u);
    }
    for (;;) {
      Id d = 0;
      while (d <= degree && buckets[d].empty())
        ++d;
      if (d > degree)
        break;
      Id u = buckets[d].back();
      buckets[d].pop_back();
      if (removed[u] || adj[u].size() != d)
        continue;
      removed[u] = true;
      // Replace the star around u by a clique on its remaining neighbors.
      for (Id v : adj[u]) {
        auto &row = adj[v];
        auto old = row.size();
        auto it = std::find(row.begin(), row.end(), u);
        *it = row.back();
        row.pop_back();
        for (Id w : adj[u])
          if (v != w && std::find(row.begin(), row.end(), w) == row.end())
            row.push_back(w);
        if (old != row.size())
          enqueue(v);
      }
    }
    std::vector<Id> rank(g.n, invalid), nodes, offsets{0}, heads;
    for (Id u = 0; u < g.n; ++u)
      if (!removed[u]) {
        rank[u] = nodes.size();
        nodes.push_back(u);
      }
    for (Id u : nodes) {
      std::sort(adj[u].begin(), adj[u].end());
      for (Id v : adj[u])
        heads.push_back(rank[v]);
      if (heads.size() >= invalid)
        throw std::overflow_error("Too many shortcuts");
      offsets.push_back(heads.size());
    }
    return py::make_tuple(array(nodes), array(offsets), array(heads));
  }

  Shortcuts(Graph &g, U32 nodes, U32 offsets, U32 heads)
      : graph(g), vertices_(nodes), offsets_(offsets), heads_(heads),
        vertex(nodes.data()), ptr(offsets.data()), head(heads.data()),
        index(g.n, invalid), transpose(heads.size()), forward(nodes.size() + 2),
        reverse(nodes.size() + 2) {
    if (nodes.size() > g.n || offsets.size() != nodes.size() + 1 ||
        ptr[0] != 0 || ptr[nodes.size()] != heads.size())
      throw std::invalid_argument("Inconsistent shortcut dimensions");
    for (Id i = 0; i < nodes.size(); ++i) {
      if (vertex[i] >= g.n || (i && vertex[i - 1] >= vertex[i]) ||
          ptr[i] > ptr[i + 1] || ptr[i + 1] > heads.size())
        throw std::invalid_argument("Invalid shortcut vertex or offsets");
      index[vertex[i]] = i;
      for (Id j = ptr[i]; j < ptr[i + 1]; ++j)
        if (head[j] >= nodes.size() || head[j] == i ||
            (j > ptr[i] && head[j - 1] >= head[j]))
          throw std::invalid_argument("Invalid shortcut neighbor");
    }
    // Both endpoints have a row for each undirected pair. Each direction
    // has its own cost, which may be infinite.
    std::vector<Id> cursor(ptr, ptr + nodes.size());
    for (Id u = 0; u < nodes.size(); ++u)
      for (Id i = ptr[u]; i < ptr[u + 1]; ++i) {
        Id v = head[i], j = cursor[v]++;
        if (j >= ptr[v + 1] || head[j] != u)
          throw std::invalid_argument("Missing reverse shortcut slot");
        transpose[i] = j;
      }
  }

private:
  // Stop on reaching any retained vertex. Expand a retained source only
  // when building a row or reconstructing a shortcut between two vertices.
  template <class Visit>
  size_t local(Side &side, const Metric &metric, Id source, bool backward,
               bool expand_source, Id target, Visit boundary) const {
    side.reset();
    side.push(source, invalid, invalid, 0, 0);
    return scan(side, metric, backward, expand_source ? source : invalid,
                target, inf, boundary);
  }

  template <class Visit>
  size_t scan(Side &side, const Metric &metric, bool backward, Id expand,
              Id target, double limit, Visit boundary) const {
    size_t count = 0;
    while (!side.pq.empty()) {
      auto [key, u, cost] = side.pq.top();
      side.pq.pop();
      if (cost != side.labels[u].cost)
        continue;
      ++count;
      if (u == target)
        break;
      if (index[u] != invalid && u != expand) {
        boundary(index[u], cost);
        continue;
      }
      graph.neighbors(u, backward, [&](Id v, Id arc) {
        double d = cost + metric.weight(graph.edges[arc]);
        if (d <= limit && d < side.labels[v].cost)
          side.push(v, u, arc, d, d);
      });
    }
    return count;
  }

  size_t unpack(Side &scratch, const Metric &metric, Id from, Id to,
                std::vector<Id> &path) {
    size_t count =
        local(scratch, metric, from, false, true, to, [](Id, double) {});
    if (!std::isfinite(scratch.cost(to)))
      throw std::runtime_error("Unreachable shortcut");
    size_t first = path.size();
    scratch.trace(to, path);
    std::reverse(path.begin() + first, path.end());
    return count;
  }

public:
  // Each range has its own labels so the builder can distribute disjoint
  // ranges to workers. Store forward weights. The reverse search uses the
  // same values at their transposed positions.
  F64 weights(const F64 &table, Id begin, Id end) const {
    if (begin > end || end > vertices_.size())
      throw std::invalid_argument("Invalid shortcut rows");
    Metric metric(table);
    F64 result(ptr[end] - ptr[begin]);
    auto *weights = result.mutable_data();
    py::gil_scoped_release release;
    std::fill_n(weights, result.size(), inf);
    Side labels(graph.n);
    for (Id i = begin; i < end; ++i) {
      local(labels, metric, vertex[i], false, true, invalid,
            [&](Id v, double d) {
              auto it = std::lower_bound(head + ptr[i], head + ptr[i + 1], v);
              if (it == head + ptr[i + 1] || *it != v)
                throw std::runtime_error("Missing shortcut boundary");
              weights[it - head - ptr[begin]] = d;
            });
    }
    return result;
  }

  py::tuple route(Id start, Id end, const F64 &table, const F64 &weights) {
    graph.check(start);
    graph.check(end);
    Metric metric(table);
    if (weights.size() != heads_.size())
      throw std::invalid_argument("Incorrect shortcut weights length");
    const double *costs = weights.data();
    std::vector<Id> path;
    if (start == end)
      return py::make_tuple(path, 0., 0);

    // A path either stays in the source region or has a first and a last
    // retained vertex. Compute both sets of boundary costs before applying
    // the bidirectional stopping rule on the reduced graph.
    forward.reset();
    reverse.reset();
    size_t count =
        local(graph.front, metric, start, false, false, invalid,
              [&](Id v, double d) { forward.push(v, invalid, invalid, d, d); });
    double best = graph.front.cost(end);
    Id meet = invalid;
    auto consider = [&](Id u, double cost) {
      if (cost < best) {
        best = cost;
        meet = u;
      }
    };
    count += local(graph.back, metric, end, true, false, invalid,
                   [&](Id v, double d) {
                     reverse.push(v, invalid, invalid, d, d);
                     consider(v, d + forward.cost(v));
                   });
    while (!forward.pq.empty() && !reverse.pq.empty() &&
           forward.pq.top().key + reverse.pq.top().key < best) {
      bool back = forward.touched.size() > reverse.touched.size();
      auto &side = back ? reverse : forward;
      auto &other = back ? forward : reverse;
      auto [key, u, cost] = side.pq.top();
      side.pq.pop();
      if (cost != side.labels[u].cost)
        continue;
      ++count;
      for (Id i = ptr[u]; i < ptr[u + 1]; ++i) {
        Id v = head[i];
        double d = cost + costs[back ? transpose[i] : i];
        if (d < side.cost(v)) {
          side.push(v, u, i, d, d);
          consider(v, d + other.cost(v));
        }
      }
    }
    if (!std::isfinite(best))
      return py::make_tuple(path, inf, count);
    if (meet == invalid) {
      graph.front.trace(end, path);
      std::reverse(path.begin(), path.end());
      return py::make_tuple(path, best, count);
    }

    // Reconstruct just the chosen shortcuts with the original weights.
    // This avoids persisting full road geometry for every table and pair.
    std::vector<Id> chain;
    for (Id u = meet; u != invalid; u = forward.labels[u].parent)
      chain.push_back(vertex[u]);
    std::reverse(chain.begin(), chain.end());
    for (Id u = reverse.labels[meet].parent; u != invalid;
         u = reverse.labels[u].parent)
      chain.push_back(vertex[u]);
    graph.front.trace(chain.front(), path);
    std::reverse(path.begin(), path.end());
    for (size_t i = 1; i < chain.size(); ++i)
      count += unpack(graph.front, metric, chain[i - 1], chain[i], path);
    graph.back.trace(chain.back(), path);
    double actual = 0;
    for (Id arc : path)
      actual += metric.weight(graph.edges[arc]);
    if (std::abs(actual - best) > 1e-10 * std::max(1., best))
      throw std::runtime_error("Inconsistent shortcut path cost");
    return py::make_tuple(path, actual, count);
  }

  py::object energy_path(Id start, Id end, const F64 &table, const F64 &weights,
                         double budget, double debt,
                         std::vector<std::pair<Id, double>> stations,
                         std::optional<size_t> limit) {
    graph.check_range(start, end, budget, debt, stations);
    for (auto &row : stations) {
      row.first = index[row.first];
      // A new station inside an eliminated region requires a full search.
      if (row.first == invalid)
        return py::none();
    }
    Metric metric(table);
    if (weights.size() != heads_.size())
      throw std::invalid_argument("Incorrect shortcut weights length");
    const double *costs = weights.data();
    if (start == end)
      return RangePath{"ok", {{}}, {}, 0}.result();

    // Unretained endpoints cannot be charging sites. Add them as a source
    // and a sink with exact access paths, including a possible direct edge.
    const Id n = vertices_.size();
    Id source = index[start] == invalid ? n : index[start];
    Id sink = index[end] == invalid ? n + 1 : index[end];
    std::unordered_map<Id, double> first, last;
    size_t count = 0;
    if (source == n)
      count += local(graph.front, metric, start, false, false, invalid,
                     [&](Id v, double d) { first[v] = d; });
    if (sink == n + 1)
      count += local(graph.back, metric, end, true, false, invalid,
                     [&](Id v, double d) { last[v] = d; });
    if (source == n && sink == n + 1 && std::isfinite(graph.front.cost(end)))
      first[sink] = last[source] = graph.front.cost(end);

    // The arc token in the range search is its head in travel order.
    auto expand = [&](Id u, bool back, auto relax) {
      if (u == n || u == n + 1) {
        if (u == (back ? sink : source))
          for (auto [v, d] : (back ? last : first))
            relax(v, back ? u : v, d);
        return;
      }
      for (Id i = ptr[u]; i < ptr[u + 1]; ++i) {
        Id v = head[i];
        relax(v, back ? u : v, costs[back ? transpose[i] : i]);
      }
      const auto &edges = back ? first : last;
      if (auto it = edges.find(u); it != edges.end())
        relax(back ? source : sink, back ? u : sink, it->second);
    };
    auto answer = find_range(forward, reverse, source, sink, budget, debt,
                             stations, limit, expand);
    for (Id &stop : answer.stops)
      stop = vertex[stop];
    Id from = start;
    for (auto &leg : answer.legs) {
      std::vector<Id> path;
      for (Id v : leg) {
        Id to = v == sink ? end : vertex[v];
        count += unpack(graph.front, metric, from, to, path);
        from = to;
      }
      leg = std::move(path);
    }
    answer.settled += count;
    return answer.result();
  }

private:
  void from_path(const std::vector<Id> &nodes, const Metric &metric,
                 const double *costs, double limit, bool back,
                 const std::vector<Id> *targets = nullptr) {
    auto &local_side = back ? graph.back : graph.front;
    auto &core = back ? reverse : forward;
    local_side.reset();
    core.reset();
    // A station-to-station search often asks for only a few nearby
    // junctions. Stop once every distinct target has its final cost.
    std::vector<bool> pending;
    size_t remaining = 0;
    if (targets) {
      if (targets->empty())
        return;
      pending.resize(vertices_.size());
      for (Id u : *targets) {
        Id v = index[u];
        if (!pending[v]) {
          pending[v] = true;
          ++remaining;
        }
      }
    }
    for (Id i = 0; i < nodes.size(); ++i)
      if (local_side.cost(nodes[i]) > 0)
        local_side.push(nodes[i], i, invalid, 0, 0);
    scan(local_side, metric, back, invalid, invalid, limit,
         [&](Id v, double d) { core.push(v, v, invalid, d, d); });
    while (!core.pq.empty()) {
      auto [key, u, cost] = core.pq.top();
      core.pq.pop();
      if (cost != core.cost(u))
        continue;
      if (targets && pending[u]) {
        pending[u] = false;
        if (!--remaining)
          break;
      }
      for (Id i = ptr[u]; i < ptr[u + 1]; ++i) {
        Id v = head[i], arc = back ? transpose[i] : i;
        double d = cost + costs[arc];
        if (d <= limit && d < core.cost(v))
          core.push(v, u, arc, d, d);
      }
    }
  }

public:
  py::object via(Id start, Id end, const F64 &table, const F64 &weights,
                 std::vector<Id> stations, double limit) {
    graph.check(start);
    graph.check(end);
    if (weights.size() != heads_.size() || !std::isfinite(limit) || limit < 0)
      throw std::invalid_argument(
          "Invalid shortcut weights or station time limit");
    for (Id &u : stations) {
      graph.check(u);
      u = index[u];
      if (u == invalid)
        return py::none();
    }
    Metric metric(table);
    if (!stations.empty()) {
      from_path({start}, metric, weights.data(), limit, false);
      from_path({end}, metric, weights.data(), limit, true);
    }
    return through_costs(forward, reverse, stations);
  }

  // With no direction requested, both an entry and an exit must be
  // reachable from the road corridor, possibly at different junctions.
  py::object connections(const std::vector<Id> &nodes,
                         const std::vector<Id> &stations, const F64 &table,
                         const F64 &weights, double limit,
                         std::optional<bool> backward) {
    if (weights.size() != heads_.size() || !std::isfinite(limit) || limit < 0)
      throw std::invalid_argument("Invalid shortcut weights or limit");
    for (Id u : nodes)
      graph.check(u);
    for (Id u : stations) {
      graph.check(u);
      if (index[u] == invalid)
        return py::none();
    }
    Metric metric(table);
    for (bool back : {false, true})
      if (!backward || *backward == back)
        from_path(nodes, metric, weights.data(), limit, back,
                  backward ? &stations : nullptr);
    Side scratch(graph.n);
    std::unordered_map<Id, std::vector<Id>> segments;
    auto trace = [&](Id u, bool back, std::vector<Id> &path) {
      std::vector<Id> arcs;
      Id anchor = (back ? reverse : forward).trace(u, arcs);
      Id root = invalid;
      if (!back) {
        root = graph.front.trace(vertex[anchor], path);
        std::reverse(path.begin(), path.end());
        std::reverse(arcs.begin(), arcs.end());
      }
      for (Id arc : arcs) {
        auto [it, fresh] = segments.try_emplace(arc);
        auto &piece = it->second;
        if (fresh)
          unpack(scratch, metric, vertex[head[transpose[arc]]],
                 vertex[head[arc]], piece);
        path.insert(path.end(), piece.begin(), piece.end());
      }
      return back ? graph.back.trace(vertex[anchor], path) : root;
    };
    if (backward) {
      py::dict answer;
      for (Id u : stations) {
        Id v = index[u];
        if ((*backward ? reverse : forward).cost(v) <= limit) {
          std::vector<Id> path;
          trace(v, *backward, path);
          answer[py::int_(u)] = py::cast(path);
        }
      }
      return answer;
    }
    py::list answer;
    for (Id u : stations) {
      Id v = index[u];
      double a = forward.cost(v), b = reverse.cost(v);
      if (a <= limit && b <= limit) {
        std::vector<Id> into, out;
        Id i = trace(v, false, into), j = trace(v, true, out);
        answer.append(py::make_tuple(u, i, j, a + b, into, out));
      }
    }
    return answer;
  }
};
