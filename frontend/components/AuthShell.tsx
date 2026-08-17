import Image from "next/image";
import { motion } from "framer-motion";
import { ThemeToggle } from "@/components/ui/ThemeToggle";
import { EASE } from "@/lib/motion";

export function AuthShell({
  title,
  subtitle,
  brand = "AnvoQ",
  children,
}: {
  title: string;
  subtitle: string;
  brand?: string;
  children: React.ReactNode;
}) {
  return (
    <div className="relative min-h-screen">
      <div className="absolute right-6 top-6 z-10  bg-paper-raised/90 shadow-sm backdrop-blur-sm">
        <ThemeToggle />
      </div>
      <motion.div
        className="grid min-h-screen md:grid-cols-2"
        initial={{ opacity: 0 }}
        animate={{ opacity: 1 }}
        transition={{ duration: 0.4, ease: EASE }}
      >
        <div className="flex flex-col  bg-paper-raised px-8 py-10 sm:px-12 sm:py-12">
          <span className="font-display text-lg tracking-tight text-text">{brand}</span>
          <div className="flex flex-1 flex-col justify-center">
            <div className="w-full max-w-sm">
              <h1 className="font-display text-3xl text-text">{title}</h1>
              <p className="mt-1 text-sm text-text-muted">{subtitle}</p>
              <div className="mt-6">{children}</div>
            </div>
          </div>
        </div>
        <div className="relative hidden overflow-hidden md:block ">
          <Image
            src="/login-image.jpg"
            alt=""
            fill
            sizes="(min-width: 768px) 50vw, 0vw"
            className="object-cover"
            preload
          />
        </div>
      </motion.div>
    </div>
  );
}
