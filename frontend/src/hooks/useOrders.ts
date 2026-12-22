import {
  keepPreviousData,
  useMutation,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query'

import {
  addToCart,
  buyNow,
  cancelOrder,
  checkout,
  clearCart,
  fetchAuctionPurchase,
  fetchCart,
  fetchOrder,
  fetchOrders,
  payOrder,
  purchaseAuction,
  removeCartItem,
  updateCartItem,
} from '../services/orders'
import type { Order, PaymentOutcome } from '../types/orders'
import { useAuth } from './useAuth'
import { catalogueKeys } from './useCatalogue'

export const orderKeys = {
  cart: ['cart'] as const,
  orders: ['orders'] as const,
  order: (id: string) => ['order', id] as const,
  auctionPurchase: (id: string) => ['auction-purchase', id] as const,
}

export function useIsBuyer(): boolean {
  const { user } = useAuth()
  return Boolean(user?.roles.includes('BUYER'))
}

export function useCart() {
  const enabled = useIsBuyer()
  return useQuery({ queryKey: orderKeys.cart, queryFn: fetchCart, enabled })
}

/** Stock and prices change with every order, so refetch what shows them. */
function useRefreshAfterOrder() {
  const queryClient = useQueryClient()
  return () => {
    for (const key of [
      orderKeys.cart,
      orderKeys.orders,
      catalogueKeys.products,
      ['product'],
      ['auction-purchase'],
    ]) {
      void queryClient.invalidateQueries({ queryKey: key })
    }
  }
}

function useCartMutation<T>(fn: (value: T) => ReturnType<typeof fetchCart>) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: fn,
    onSuccess: (cart) => queryClient.setQueryData(orderKeys.cart, cart),
  })
}

export const useAddToCart = () =>
  useCartMutation(({ productId, quantity }: { productId: string; quantity: number }) =>
    addToCart(productId, quantity),
  )
export const useUpdateCartItem = () =>
  useCartMutation(({ itemId, quantity }: { itemId: string; quantity: number }) =>
    updateCartItem(itemId, quantity),
  )
export const useRemoveCartItem = () => useCartMutation(removeCartItem)
export const useClearCart = () => useCartMutation(() => clearCart())

export function useCheckout() {
  const refresh = useRefreshAfterOrder()
  return useMutation({
    mutationFn: (key: string) => checkout(key),
    onSettled: refresh,
  })
}

export function useBuyNow() {
  const refresh = useRefreshAfterOrder()
  return useMutation({
    mutationFn: ({
      productId,
      quantity,
      key,
    }: {
      productId: string
      quantity: number
      key: string
    }) => buyNow(productId, quantity, key),
    onSettled: refresh,
  })
}

export function useAuctionPurchase(productId: string, enabled: boolean) {
  return useQuery({
    queryKey: orderKeys.auctionPurchase(productId),
    queryFn: () => fetchAuctionPurchase(productId),
    enabled,
    retry: false,
  })
}

export function usePurchaseAuction(productId: string) {
  const refresh = useRefreshAfterOrder()
  return useMutation({
    mutationFn: () => purchaseAuction(productId),
    onSettled: refresh,
  })
}

export function useOrders(page: number) {
  const enabled = useIsBuyer()
  return useQuery({
    queryKey: [...orderKeys.orders, page],
    queryFn: () => fetchOrders(page),
    placeholderData: keepPreviousData,
    enabled,
  })
}

export function useOrder(orderId: string | undefined) {
  return useQuery({
    queryKey: orderKeys.order(orderId ?? ''),
    queryFn: () => fetchOrder(orderId as string),
    enabled: Boolean(orderId),
    retry: false,
  })
}

export function usePayOrder() {
  const queryClient = useQueryClient()
  const refresh = useRefreshAfterOrder()
  return useMutation({
    mutationFn: ({ order, simulate }: { order: Order; simulate: PaymentOutcome }) =>
      payOrder(order, simulate),
    onSuccess: (order) => queryClient.setQueryData(orderKeys.order(order.id), order),
    onSettled: (_data, _error, { order }) => {
      void queryClient.invalidateQueries({ queryKey: orderKeys.order(order.id) })
      refresh()
    },
  })
}

export function useCancelOrder() {
  const queryClient = useQueryClient()
  const refresh = useRefreshAfterOrder()
  return useMutation({
    mutationFn: cancelOrder,
    onSuccess: (order) => queryClient.setQueryData(orderKeys.order(order.id), order),
    onSettled: refresh,
  })
}
