#pragma once
#include "network.hpp"
#include <map>
#include <unordered_map>
#include <unordered_set>

namespace roads {
// A via-way turn constraint depends on how the driver reached a junction.
// Start a small sequence matcher on entry from the specified way. Clone a
// road state only while one or more matching sequences remain active.
struct WaySequence {
  std::vector<Id> ways; // from, ordered via ways, to
  bool only;
};

class TurnSequences {
  struct Step {
    Id way, next; // physical destination, wildcard on the final turn
    bool only;
  };
  using Segment = std::pair<Id, Id>;
  std::unordered_map<Id, std::vector<Segment>> roads;
  std::vector<Step> steps;
  std::unordered_map<uint64_t, std::vector<Id>> starts;
  std::vector<bool> entry;

  static uint64_t key(Id at, Id from) { return (uint64_t(at) << 32) | from; }

  // Interpret only unambiguous intersections. Disconnected or branched
  // via ways are recorded as unsupported instead of guessing a direction.
  Id intersection(Id from, Id to) const {
    Id node = invalid;
    for (auto a : roads.at(from))
      for (auto b : roads.at(to))
        if (a.second == b.first) {
          if (node != invalid && node != a.second)
            return invalid;
          node = a.second;
        }
    return node;
  }
  bool insert(const WaySequence &rule) {
    const auto &ways = rule.ways;
    Id first = intersection(ways[0], ways[1]);
    if (first == invalid)
      return false;
    std::vector<Step> path;
    Id v = first;
    for (size_t j = 1; j + 1 < ways.size(); j++) {
      Id target = intersection(ways[j], ways[j + 1]);
      if (target == invalid || target == v)
        return false;
      std::unordered_set<Id> seen;
      while (v != target) {
        seen.insert(v);
        Id next = invalid;
        for (auto [u, w] : roads.at(ways[j]))
          if (v == u && !seen.contains(w)) {
            if (next != invalid && next != w)
              return false;
            next = w;
          }
        if (next == invalid)
          return false;
        path.push_back({ways[j], next, rule.only});
        v = next;
      }
    }
    entry[first] = true;
    starts[key(first, ways[0])].push_back(steps.size());
    steps.insert(steps.end(), path.begin(), path.end());
    steps.push_back({ways.back(), invalid, rule.only});
    return true;
  }

public:
  size_t expand(const std::vector<WaySequence> &rules,
                std::vector<Point> &points, std::vector<Id> &ptr,
                std::vector<Arc> &arcs, const std::vector<Id> &turn_bases) {
    if (rules.empty())
      return 0;
    Id n = points.size(), real = n - turn_bases.size();
    auto physical = [&](Id v) { return v < real ? v : turn_bases[v - real]; };
    entry.resize(real);
    for (auto &r : rules)
      for (auto id : r.ways)
        roads.try_emplace(id);
    for (Id u = 0; u < real; u++)
      for (Id i = ptr[u]; i < ptr[u + 1]; i++) {
        auto it = roads.find(arcs[i].way);
        if (it != roads.end())
          it->second.emplace_back(u, physical(arcs[i].head));
      }
    size_t omitted = 0;
    for (auto &r : rules)
      if (!insert(r))
        omitted++;
    roads.clear();
    // Keep any previously applied via-node restrictions in the base.
    using State = std::pair<Id, std::vector<Id>>;
    std::map<State, Id> lookup;
    std::vector<State> states;
    auto state = [&](Id base, std::vector<Id> active) {
      if (active.empty())
        return base;
      std::sort(active.begin(), active.end());
      active.erase(std::unique(active.begin(), active.end()), active.end());
      auto [it, created] =
          lookup.try_emplace(State{base, std::move(active)}, n + states.size());
      if (created)
        states.push_back(it->first);
      return it->second;
    };
    for (auto &arc : arcs) {
      auto v = physical(arc.head);
      if (!entry[v])
        continue;
      auto it = starts.find(key(v, arc.way));
      if (it != starts.end())
        arc.head = state(arc.head, it->second);
    }
    // The loop also visits states created by overlapping restrictions.
    for (size_t k = 0; k < states.size(); k++) {
      auto [u, active] = states[k];
      points.push_back(points[u]);
      for (Id i = ptr[u]; i < ptr[u + 1]; i++) {
        Arc out = arcs[i];
        Id v = out.head;
        std::vector<Id> next;
        if (v >= n) {
          next = states[v - n].second;
          v = states[v - n].first;
        }
        bool blocked = false, only = false, matched = false;
        for (Id index : active) {
          auto s = steps[index];
          only |= s.only;
          if (s.way != out.way || (s.next != invalid && s.next != physical(v)))
            continue;
          matched |= s.only;
          if (s.next == invalid)
            blocked |= !s.only;
          else
            next.push_back(index + 1);
        }
        if (blocked || (only && !matched))
          continue;
        out.head = state(v, std::move(next));
        arcs.push_back(out);
      }
      if (arcs.size() >= invalid || points.size() >= invalid)
        throw std::runtime_error("Too many turn sequence states");
      ptr.push_back(arcs.size());
    }
    return omitted;
  }
};
} // namespace roads
