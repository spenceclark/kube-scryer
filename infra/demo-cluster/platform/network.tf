# Default-deny ingress in data, with shop, batch and data itself allowed in.
resource "kubernetes_manifest" "network" {
  for_each   = local.cluster_docs["network.yaml"]
  manifest   = each.value
  depends_on = [kubernetes_manifest.namespace]
}
