public class Factorial {
    public static long fact(long n) {
        long res = 1;
        long i = 2;
        if (n <= 1) {
            return 1;
        }
        do {
            res *= i;
            i++;
        } while (i <= n);
        return res;
    }

    public static void main(String[] args) {
        long f5 = fact(5);
        long ans = f5 + Math.max(10, 25);
        // 120 + 25 = 145
        System.out.println(ans);
    }
}
