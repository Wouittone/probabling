#pragma once
#include "network.hpp"

namespace roads {
struct Incoming {
  Id tail, id;
};
struct Reverse {
  std::vector<Id> ptr;
  std::vector<Incoming> edges;
  Reverse(const std::vector<Id> &offsets, const std::vector<Arc> &arcs) {
    ptr.resize(offsets.size());
    for (const auto &e : arcs)
      ++ptr[e.head + 1];
    for (size_t i = 1; i < ptr.size(); i++)
      ptr[i] += ptr[i - 1];
    edges.resize(arcs.size());
    auto cursor = ptr;
    for (Id u = 0; u + 1 < offsets.size(); ++u)
      for (Id i = offsets[u]; i < offsets[u + 1]; i++)
        edges[cursor[arcs[i].head]++] = {u, i};
  }

  // Iterative Kosaraju. Ignore small isolated parking/access fragments
  // when snapping, while preserving island road networks.
  std::vector<Id> component_sizes(const std::vector<Id> &offsets,
                                  const std::vector<Arc> &arcs) const {
    const Id n = offsets.size() - 1;
    std::vector<bool> visited(n);
    std::vector<Id> order;
    order.reserve(n);
    std::vector<std::pair<Id, Id>> stack;
    for (Id root = 0; root < n; ++root) {
      if (visited[root])
        continue;
      visited[root] = true;
      stack.emplace_back(root, offsets[root]);
      while (!stack.empty()) {
        auto &[u, cursor] = stack.back();
        if (cursor == offsets[u + 1]) {
          order.push_back(u);
          stack.pop_back();
          continue;
        }
        auto v = arcs[cursor++].head;
        if (!visited[v]) {
          visited[v] = true;
          stack.emplace_back(v, offsets[v]);
        }
      }
    }
    std::vector<Id> sizes(n);
    std::vector<Id> queue;
    for (auto it = order.rbegin(); it != order.rend(); it++) {
      Id root = *it;
      if (!visited[root])
        continue;
      queue.clear();
      queue.push_back(root);
      visited[root] = false;
      for (size_t i = 0; i < queue.size(); i++) {
        auto u = queue[i];
        for (Id j = ptr[u]; j < ptr[u + 1]; j++) {
          Id v = edges[j].tail;
          if (visited[v]) {
            visited[v] = false;
            queue.push_back(v);
          }
        }
      }
      for (Id i : queue)
        sizes[i] = queue.size();
    }
    return sizes;
  }
};
} // namespace roads
