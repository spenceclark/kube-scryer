# Deliberately no kubeconfig output: it is an admin credential. `demo up` saves a context with
# doctl instead, and the other stacks read credentials from the data source.
output "cluster_name" {
  value = digitalocean_kubernetes_cluster.demo.name
}

output "cluster_id" {
  value = digitalocean_kubernetes_cluster.demo.id
}

output "kubernetes_version" {
  value = digitalocean_kubernetes_cluster.demo.version
}

output "region" {
  value = digitalocean_kubernetes_cluster.demo.region
}
