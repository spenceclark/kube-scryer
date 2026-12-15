# A second, tainted pool that autoscales: taints, tolerations, a second pool and
# cluster-autoscaler events. Only workloads that tolerate workload=batch land here.
resource "digitalocean_kubernetes_node_pool" "batch" {
  count = var.enable_batch_pool ? 1 : 0

  cluster_id = digitalocean_kubernetes_cluster.demo.id
  name       = "batch"
  size       = var.batch_size
  auto_scale = true
  min_nodes  = 1
  max_nodes  = var.batch_max_nodes
  labels     = { pool = "batch" }
  tags       = var.tags

  taint {
    key    = "workload"
    value  = "batch"
    effect = "NoSchedule"
  }
}
