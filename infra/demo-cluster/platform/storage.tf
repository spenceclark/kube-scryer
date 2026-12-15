# The demo-critical PriorityClass. (DOKS already ships do-block-storage-retain.)
resource "kubernetes_manifest" "storage" {
  for_each = local.cluster_docs["storage.yaml"]
  manifest = each.value
}
