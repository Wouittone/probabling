#pragma once
// Each side has a Dijkstra queue ordered by kWh used since its most recent
// charge. One sweep adds all feasible road movements after one more stop.
// The forward and reverse sweeps alternate. A previously cheaper label at
// the same junction has at least as much energy and used no more stops.
struct RangeSide {
  struct Root {
    Id node, parent;
    double access;
    std::vector<Id> path;
  };
  Side &side;
  std::vector<Root> roots;
  std::vector<bool> activated;
  bool reverse;
  size_t settled = 0;
  RangeSide(Side &workspace, Id node, double debt, size_t count, bool rev)
      : side(workspace), roots{{node, invalid, 0, {}}}, activated(count),
        reverse(rev) {
    side.reset();
    side.push(node, 0, invalid, debt, debt);
  }

  template <class Neighbors>
  Id grow(const RangeSide &other, double budget, Neighbors neighbors) {
    while (!side.pq.empty()) {
      auto [key, u, used] = side.pq.top();
      side.pq.pop();
      if (used != side.labels[u].cost)
        continue;
      ++settled;
      if (used + other.side.labels[u].cost <= budget)
        return u;
      neighbors(u, reverse, [&](Id v, Id arc, double energy) {
        double d = used + energy;
        if (d <= budget && d < side.labels[v].cost)
          side.push(v, u, arc, d, d);
      });
    }
    return invalid;
  }

  bool recharge(const std::vector<std::pair<Id, double>> &stations,
                double budget) {
    auto before = roots.size();
    for (size_t i = 0; i < stations.size(); ++i) {
      if (activated[i])
        continue;
      auto [u, access] = stations[i];
      auto used = side.labels[u].cost;
      // The first leg to a charger exactly at the origin may have zero
      // length. In that case even an empty pack can start a session there.
      bool here = !reverse && roots.front().node == u && access == 0;
      if ((!here && used + access > budget) || access >= used)
        continue;
      activated[i] = true;
      Root r{u, invalid, access, {}};
      r.parent = side.trace(u, r.path);
      if (!reverse)
        std::reverse(r.path.begin(), r.path.end());
      roots.push_back(std::move(r));
    }
    // Snapshot the incoming legs before modifying any predecessor chain.
    // The outbound access is part of the next leg's energy bill.
    for (size_t i = before; i < roots.size(); ++i) {
      auto &r = roots[i];
      side.push(r.node, i, invalid, r.access, r.access);
    }
    return roots.size() > before;
  }
};

inline py::tuple range_result(const RangeSide &left, const RangeSide &right,
                              Id meeting, const char *status) {
  std::vector<Id> stops;
  std::vector<std::vector<Id>> legs;
  if (meeting != invalid) {
    std::vector<Id> middle;
    Id a = left.side.trace(meeting, middle);
    std::reverse(middle.begin(), middle.end());
    Id b = right.side.trace(meeting, middle);
    while (a) {
      const auto &r = left.roots[a];
      legs.push_back(r.path);
      stops.push_back(r.node);
      a = r.parent;
    }
    std::reverse(legs.begin(), legs.end());
    std::reverse(stops.begin(), stops.end());
    legs.push_back(std::move(middle));
    while (b) {
      const auto &r = right.roots[b];
      legs.push_back(r.path);
      stops.push_back(r.node);
      b = r.parent;
    }
  }
  return py::make_tuple(status, legs, stops, left.settled + right.settled);
}
